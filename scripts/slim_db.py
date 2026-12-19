#!/usr/bin/env python3
"""Shrink the pipeline DuckDB before it is pushed to the data branch.

Removes what nothing reads and rewrites the file compactly (DuckDB never gives freed
blocks back to the file, so dropping alone does not shrink it):

* ``raw_staging``            dlt's staging copies of merged tables (re-created on every load)
* ``main_dbt_test__audit``   empty ``--store-failures`` tables, ~0.27 MB of blocks each
* everything in ``main``     stale tables from before dbt got per-layer schemas

Usage:
    python scripts/slim_db.py [--db ontario_grid.duckdb]
"""
from __future__ import annotations

import argparse
import os

import duckdb

DROP_SCHEMAS = ["raw_staging", "main_dbt_test__audit"]


def slim(db_path: str) -> tuple[float, float]:
    """Drop unused objects and compact ``db_path`` in place. Returns (MB before, MB after)."""
    before = os.path.getsize(db_path) / 1e6
    con = duckdb.connect(db_path)
    for schema in DROP_SCHEMAS:
        con.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    for (name,) in con.execute(
            "SELECT view_name FROM duckdb_views() WHERE schema_name = 'main' AND NOT internal"
    ).fetchall():
        con.execute(f'DROP VIEW IF EXISTS main."{name}" CASCADE')
    for (name,) in con.execute(
            "SELECT table_name FROM duckdb_tables() WHERE schema_name = 'main'").fetchall():
        con.execute(f'DROP TABLE IF EXISTS main."{name}" CASCADE')
    con.close()

    # Rewrite into a fresh file so the freed blocks are actually released.
    tmp = db_path + ".slim"
    if os.path.exists(tmp):
        os.remove(tmp)
    con = duckdb.connect(db_path)
    con.execute(f"ATTACH '{tmp}' AS _compacted")
    con.execute("COPY FROM DATABASE " + _db_name(con, db_path) + " TO _compacted")
    con.execute("DETACH _compacted")
    con.close()
    os.replace(tmp, db_path)
    return before, os.path.getsize(db_path) / 1e6


def _db_name(con: duckdb.DuckDBPyConnection, db_path: str) -> str:
    """Catalog name DuckDB gave the main database (the file's stem)."""
    return con.execute("SELECT current_database()").fetchone()[0]


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="ontario_grid.duckdb")
    args = ap.parse_args()
    b, a = slim(args.db)
    print(f"slimmed {args.db}: {b:.1f} MB -> {a:.1f} MB")
