"""One-time, offline conversion of the historical tables to UTC TIMESTAMPTZ.

State handled: tables holding naive wall-clock TIMESTAMPs after the earlier
Eastern fix (marker ``tz_eastern_v1``). Gridwatch rows are Eastern wall-clock with
DST; IESO rows are Eastern *Standard* Time wall-clock (UTC-5, no DST). Each table
is converted to TIMESTAMPTZ (UTC) and the marker ``tz_utc_v2`` is recorded.
Tables already TIMESTAMPTZ are left alone, so it is safe to re-run.

Rows lost to the earlier wall-clock fall-back collapse are only recovered by
re-running ``migrate_historical.py`` (Gridwatch) / the IESO re-ingest (odc-g6x).

Usage:
    python scripts/fix_historical_timezone.py [--db ontario_grid.duckdb]
"""
from __future__ import annotations

import argparse

import duckdb

MARKER = "tz_utc_v2"
PRIOR_MARKER = "tz_eastern_v1"
# table → SQL turning the stored naive wall-clock into a UTC instant
CONVERSIONS = {
    "gridwatch_readings_historical": "timestamp::TIMESTAMP AT TIME ZONE 'America/Toronto'",
    "ieso_generation_historical": "(timestamp::TIMESTAMP + INTERVAL 5 HOUR) AT TIME ZONE 'UTC'",
}


def _column_type(con: duckdb.DuckDBPyConnection, table: str) -> str | None:
    row = con.execute(
        "SELECT data_type FROM information_schema.columns "
        "WHERE table_schema = 'raw' AND table_name = ? AND column_name = 'timestamp'",
        [table],
    ).fetchone()
    return row[0] if row else None


def fix(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute("CREATE TABLE IF NOT EXISTS raw._fixes (name VARCHAR PRIMARY KEY)")
    applied = {r[0] for r in con.execute("SELECT name FROM raw._fixes").fetchall()}
    if MARKER in applied:
        print(f"  {MARKER} already applied — nothing to do")
        return
    for table, expr in CONVERSIONS.items():
        col_type = _column_type(con, table)
        if col_type is None:
            continue
        if col_type != "TIMESTAMP":
            print(f"  {table}: already {col_type} — skipped")
            continue
        if PRIOR_MARKER not in applied:
            print(f"  {table}: unknown wall-clock convention (no {PRIOR_MARKER}) — "
                  "skipped; re-run migrate_historical.py instead")
            continue
        con.execute(
            f"ALTER TABLE raw.{table} ALTER timestamp SET DATA TYPE TIMESTAMPTZ USING {expr}"
        )
        n = con.execute(f"SELECT count(*) FROM raw.{table}").fetchone()[0]
        print(f"  {table}: converted to UTC TIMESTAMPTZ, {n:,} rows")
    con.execute("INSERT INTO raw._fixes VALUES (?)", [MARKER])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="ontario_grid.duckdb")
    args = parser.parse_args()
    con = duckdb.connect(args.db)
    try:
        fix(con)
    finally:
        con.close()
