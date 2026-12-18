"""Hourly output of each gas plant, loaded straight into DuckDB (not via dlt).

Used to estimate CO2e for hours Gridwatch is missing (see transform models
``int_gas_emissions_est`` and the ``gas_emission_factors`` seed).

Why not dlt: dlt adds an incompressible ``_dlt_id`` per row, which made this
3.3M-row table ~41 bytes/row (~136 MB, over GitHub's 100 MB file limit) against
~3 bytes/row loaded directly. Rows go in chronologically sorted so DuckDB compresses
them well, and a re-load of a month deletes that month first, so runs are idempotent.
"""
from __future__ import annotations

import datetime as dt

import duckdb
import pandas as pd

from pipelines.ieso.source import _next_month, read_monthly_report

TABLE = "raw.ieso_gas_output"
FIRST_MONTH = dt.date(2019, 5, 1)       # first monthly generator report


def gas_rows(year: int, month: int) -> pd.DataFrame:
    """Long ``(timestamp, generator, output_mw)`` rows for one month's gas plants.

    IESO times are hour-ending EST: ``Hour N`` starts at ``N-1`` EST (= +5 h UTC).
    Blank cells (plant did not report) are dropped, not zero-filled.
    """
    out = read_monthly_report(year, month)
    if out is None:
        return pd.DataFrame(columns=["timestamp", "generator", "output_mw"])
    gas = out[out["fuel"] == "gas"]
    hour_cols = [c for c in gas.columns if c.startswith("Hour ")]
    long = gas.melt(id_vars=["Delivery Date", "Generator"], value_vars=hour_cols,
                    var_name="h", value_name="output_mw").dropna(subset=["output_mw"])
    hours = long["h"].str.extract(r"(\d+)")[0].astype(int)
    long["timestamp"] = (
        pd.to_datetime(long["Delivery Date"]) + pd.to_timedelta(hours - 1 + 5, unit="h")
    ).dt.tz_localize("UTC")
    long = long.rename(columns={"Generator": "generator"})
    return long[["timestamp", "generator", "output_mw"]].sort_values(
        ["timestamp", "generator"]).reset_index(drop=True)


def _start_month(con: duckdb.DuckDBPyConnection, start: dt.date | None) -> dt.date:
    if start:
        return dt.date(start.year, start.month, 1)
    exists = con.execute(
        "SELECT 1 FROM information_schema.tables "
        "WHERE table_schema = 'raw' AND table_name = 'ieso_gas_output'").fetchone()
    last = con.execute(f"SELECT max(timestamp) FROM {TABLE}").fetchone()[0] if exists else None
    if last is None:
        return FIRST_MONTH
    # Re-read the last loaded month: it may have been partial.
    return dt.date(last.year, last.month, 1)


def load_gas_output(db_path: str, start: dt.date | None = None,
                    end: dt.date | None = None) -> int:
    """Load gas-plant output from ``start`` (default: resume) through ``end`` (today).

    Returns the number of rows written. Months that cannot be fetched are reported
    by the reader and skipped, leaving any existing rows for them untouched.
    """
    end = end or dt.date.today()
    con = duckdb.connect(db_path)
    try:
        con.execute("CREATE SCHEMA IF NOT EXISTS raw")
        con.execute(f"CREATE TABLE IF NOT EXISTS {TABLE} "
                    "(timestamp TIMESTAMPTZ NOT NULL, generator VARCHAR NOT NULL, "
                    "output_mw DOUBLE)")
        cursor, written = _start_month(con, start), 0
        while cursor <= end:
            rows = gas_rows(cursor.year, cursor.month)
            if len(rows):
                nxt = _next_month(cursor)
                # The month's hours run from 00:00 EST on the 1st to 23:00 EST on its last day.
                con.execute(
                    f"DELETE FROM {TABLE} WHERE timestamp >= ?::TIMESTAMPTZ "
                    "AND timestamp < ?::TIMESTAMPTZ",
                    [f"{cursor.isoformat()} 00:00:00-05:00", f"{nxt.isoformat()} 00:00:00-05:00"])
                con.register("month_rows", rows)
                con.execute(f"INSERT INTO {TABLE} SELECT * FROM month_rows")
                con.unregister("month_rows")
                written += len(rows)
            cursor = _next_month(cursor)
        print(f"IESO gas output: wrote {written:,} rows to {TABLE}")
        return written
    finally:
        con.close()
