#!/usr/bin/env python3
"""One-time migration: load historical data from ontario-grid-data into DuckDB.

Fetches CSV files directly from the public ontario-grid-data GitHub repo.
No local checkout needed.

Usage:
    python scripts/migrate_historical.py
    python scripts/migrate_historical.py --sources gridwatch ieso oeb
    python scripts/migrate_historical.py --data-dir /path/to/ontario-grid-data  # local override
"""
from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path
from urllib.parse import quote

import duckdb
import numpy as np
import pandas as pd
import requests

DB_PATH = "ontario_grid.duckdb"

RAW_BASE = "https://raw.githubusercontent.com/ryanfobel/ontario-grid-data/main/data/clean"
OEB_RATE_FILES = [
    "Tiered rates.csv",
    "Time-of-Use (TOU) rates.csv",
    "Ultra-Low Overnight (ULO).csv",
]

# Column mapping: old gridwatch summary.csv → dlt raw.gridwatch_readings schema
GRIDWATCH_COL_MAP = {
    "nuclear (MW)":             "nuclear_mw",
    "hydro (MW)":               "hydro_mw",
    "gas (MW)":                 "gas_mw",
    "wind (MW)":                "wind_mw",
    "biofuel (MW)":             "biofuel_mw",
    "solar (MW)":               "solar_mw",
    "nuclear (%)":              "nuclear_pct",
    "hydro (%)":                "hydro_pct",
    "gas (%)":                  "gas_pct",
    "wind (%)":                 "wind_pct",
    "biofuel (%)":              "biofuel_pct",
    "solar (%)":                "solar_pct",
    "Imports (MW)":             "imports_mw",
    "Exports (MW)":             "exports_mw",
    "Net Import/Exports (MW)":  "net_import_exports_mw",
    "Power Generated (MW)":     "power_generated_mw",
    "Ontario Demand (MW)":      "ontario_demand_mw",
    "Total Emissions (tonnes)": "total_emissions_tonnes",
    "CO2e Intensity (g/kWh)":  "co2e_intensity_gco2_per_kwh",
}



def _gridwatch_to_utc(idx: pd.Index) -> pd.Index:
    """Old-repo Gridwatch labels → true UTC instants.

    The page shows local Eastern time with DST (verified: live readings match IESO
    exactly only under that reading). ontario-grid-data's scraper treated those
    times as fixed EST (``tz_localize(-5 h)``), so each label's instant is the page
    time + 5 h. In summer that is an hour late. Recover the page wall clock by
    subtracting 5 h, then localize it as Eastern with DST. Repeated fall-back hours
    resolve to the first (EDT) occurrence and are de-duplicated by the caller.
    """
    wall = (pd.to_datetime(idx, utc=True) - pd.Timedelta(hours=5)).tz_localize(None)
    utc = wall.tz_localize(
        "America/Toronto", ambiguous=np.ones(len(wall), dtype=bool),
        nonexistent="shift_forward",
    ).tz_convert("UTC")
    return utc.strftime("%Y-%m-%dT%H:%M:%S+00:00")


def _fetch_csv(url: str) -> pd.DataFrame | None:
    try:
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        return pd.read_csv(io.StringIO(r.text), index_col=0, low_memory=False)
    except requests.HTTPError as e:
        print(f"  Warning: {url} → {e}", file=sys.stderr)
        return None


# ── Gridwatch ─────────────────────────────────────────────────────────────

def migrate_gridwatch(con: duckdb.DuckDBPyConnection, data_dir: Path | None) -> None:
    if data_dir:
        path = data_dir / "clean" / "gridwatch.ca" / "hourly" / "summary.csv"
        if not path.exists():
            print(f"  Skipping gridwatch — not found: {path}")
            return
        df = pd.read_csv(path, index_col=0)
    else:
        url = f"{RAW_BASE}/gridwatch.ca/hourly/summary.csv"
        print(f"  Fetching {url}")
        df = _fetch_csv(url)
        if df is None:
            return

    df.index.name = "timestamp"
    df.index = _gridwatch_to_utc(df.index)
    df = df.rename(columns=GRIDWATCH_COL_MAP)
    keep = [c for c in df.columns if c in GRIDWATCH_COL_MAP.values()]
    df = df[keep].reset_index().drop_duplicates(subset=["timestamp"])

    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    # Historical tables are a full snapshot: rebuild so re-runs correct earlier loads.
    con.execute("DROP TABLE IF EXISTS raw.gridwatch_readings_historical")
    con.execute("""
        CREATE TABLE raw.gridwatch_readings_historical AS
        SELECT timestamp::TIMESTAMPTZ AS timestamp, * EXCLUDE (timestamp) FROM df WHERE 1=0
    """)
    con.execute("""
        INSERT INTO raw.gridwatch_readings_historical BY NAME
        SELECT timestamp::TIMESTAMPTZ AS timestamp, * EXCLUDE (timestamp) FROM df
        WHERE timestamp::TIMESTAMPTZ NOT IN (SELECT timestamp FROM raw.gridwatch_readings_historical)
    """)
    print(f"  gridwatch: {len(df):,} rows")


# ── IESO ──────────────────────────────────────────────────────────────────

def migrate_ieso(con: duckdb.DuckDBPyConnection, data_dir: Path | None) -> None:
    """IESO history is no longer migrated from ontario-grid-data.

    The pipeline fetches it from IESO itself (complete, and correctly timestamped):
        python pipeline.py --sources ieso --ieso-start 2010-01-01
    """
    print("  IESO: skipped — load it with: pipeline.py --sources ieso --ieso-start 2010-01-01")


# ── OEB rates ─────────────────────────────────────────────────────────────

def migrate_oeb(con: duckdb.DuckDBPyConnection, data_dir: Path | None) -> None:
    rows: list[dict] = []

    for filename in OEB_RATE_FILES:
        rate_type = filename.replace(".csv", "")
        if data_dir:
            path = data_dir / "clean" / "oeb.ca" / "electricity" / filename
            if not path.exists():
                print(f"  Skipping OEB {filename} — not found")
                continue
            df = pd.read_csv(path, index_col=0, parse_dates=True)
        else:
            url = f"{RAW_BASE}/oeb.ca/electricity/{quote(filename)}"
            print(f"  Fetching OEB {filename}")
            try:
                r = requests.get(url, timeout=30)
                r.raise_for_status()
                df = pd.read_csv(io.StringIO(r.text), index_col=0, parse_dates=True)
            except requests.HTTPError as e:
                print(f"  Warning: {e}", file=sys.stderr)
                continue

        df.index.name = "effective_date"
        for ts, row in df.iterrows():
            for col, val in row.items():
                rows.append({
                    "effective_date": pd.Timestamp(ts).date().isoformat(),
                    "rate_type": rate_type,
                    "rate_column": str(col),
                    "value_cents_per_kwh": float(val) if pd.notna(val) else None,
                })

    if not rows:
        print("  OEB: no rows found")
        return

    result = pd.DataFrame(rows).drop_duplicates(
        subset=["effective_date", "rate_type", "rate_column"]
    )
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute("CREATE TABLE IF NOT EXISTS raw.oeb_rates_historical AS SELECT * FROM result WHERE 1=0")
    con.execute("""
        INSERT INTO raw.oeb_rates_historical BY NAME
        SELECT * FROM result
        WHERE (effective_date, rate_type, rate_column)
          NOT IN (SELECT effective_date, rate_type, rate_column FROM raw.oeb_rates_historical)
    """)
    print(f"  OEB: {len(result):,} rows")


# ── Entry point ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--data-dir", type=Path, default=None,
        help="Local ontario-grid-data checkout (default: fetch from GitHub)",
    )
    parser.add_argument("--db", default=DB_PATH)
    parser.add_argument(
        "--sources", nargs="*", choices=["gridwatch", "ieso", "oeb"],
        default=["gridwatch", "ieso", "oeb"],
    )
    args = parser.parse_args()

    src = f"local:{args.data_dir}" if args.data_dir else "github:ryanfobel/ontario-grid-data"
    print(f"Migrating historical data from {src} → {args.db}")
    con = duckdb.connect(args.db)

    if "gridwatch" in args.sources:
        print("Gridwatch:")
        migrate_gridwatch(con, args.data_dir)

    if "ieso" in args.sources:
        print("IESO:")
        migrate_ieso(con, args.data_dir)

    if "oeb" in args.sources:
        print("OEB:")
        migrate_oeb(con, args.data_dir)

    con.close()
    print("Done.")
