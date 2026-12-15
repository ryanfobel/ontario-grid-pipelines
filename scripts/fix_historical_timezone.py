"""One-time, offline fix: historical tables stored UTC wall-clock; convert to Eastern.

migrate_historical.py used to store ``to_datetime(utc=True)`` wall-clock values.
The convention is now naive America/Toronto wall-clock (see pipelines/timeutil.py).
This converts rows already in the DB and records a marker so it runs only once.

Usage:
    python scripts/fix_historical_timezone.py [--db ontario_grid.duckdb]
"""
from __future__ import annotations

import argparse

import duckdb

MARKER = "tz_eastern_v1"
TABLES = ["gridwatch_readings_historical", "ieso_generation_historical"]


def fix(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute("CREATE TABLE IF NOT EXISTS raw._fixes (name VARCHAR PRIMARY KEY)")
    if con.execute("SELECT 1 FROM raw._fixes WHERE name = ?", [MARKER]).fetchone():
        print(f"  {MARKER} already applied — nothing to do")
        return
    for table in TABLES:
        exists = con.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = 'raw' AND table_name = ?", [table]
        ).fetchone()
        if not exists:
            continue
        con.execute(
            f"UPDATE raw.{table} SET timestamp = "
            "timezone('America/Toronto', timestamp AT TIME ZONE 'UTC')"
        )
        # Fall-back hours now share a wall-clock value; keep one row per timestamp.
        con.execute(
            f"DELETE FROM raw.{table} WHERE rowid NOT IN "
            f"(SELECT min(rowid) FROM raw.{table} GROUP BY timestamp)"
        )
        n = con.execute(f"SELECT count(*) FROM raw.{table}").fetchone()[0]
        print(f"  {table}: converted, {n:,} rows")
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
