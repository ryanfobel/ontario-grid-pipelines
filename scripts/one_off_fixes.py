"""One-off, auditable data fixes for the live DB, each applied at most once.

Every fix has a name recorded in ``raw._fixes`` after it runs, so re-running this
script (the migrate workflow does) is a no-op. Each fix is guarded so it only
touches the exact rows it was written for.

Usage:
    python scripts/one_off_fixes.py [--db ontario_grid.duckdb]
"""
from __future__ import annotations

import argparse

import duckdb

# name → (table, SQL[, precondition SQL returning a boolean]). The SQL must be limited to the
# rows it targets; a failing precondition leaves the fix unapplied (and unrecorded).
FIXES: dict[str, tuple] = {
    # Written by the first CI run after the timezone fix, before live timestamps carried
    # an offset: the Eastern wall clock was loaded as UTC (07:00 EST stored as 12:00Z).
    # It duplicates the correct 17:00Z reading (identical totals).
    "stale_live_row_20261215_1200z": (
        "gridwatch_readings",
        "DELETE FROM raw.gridwatch_readings "
        "WHERE timestamp = TIMESTAMPTZ '2026-12-15 12:00:00+00' "
        "AND power_generated_mw = (SELECT power_generated_mw FROM raw.gridwatch_readings "
        "WHERE timestamp = TIMESTAMPTZ '2026-12-15 17:00:00+00')",
    ),
    # Scraped 2026-12-18 06:20Z but stamped 21.7 h in the future (page showed a bad date).
    "future_dated_live_row_20261219_0400z": (
        "gridwatch_readings",
        "DELETE FROM raw.gridwatch_readings "
        "WHERE timestamp = TIMESTAMPTZ '2026-12-19 04:00:00+00' "
        "AND _dlt_load_id::DOUBLE < 1797600000",   # loaded 2026-12-18, long before that hour
    ),
    # The first three live rows (Jun 18/19, Jul 7) were loaded by pre-fix code in a UTC
    # session: the page's local EDT wall clock was stored as if it were UTC. Each matches an
    # IESO hour exactly at +4 h (EDT), which is the true instant.
    "shift_prefix_live_rows_edt": (
        "gridwatch_readings",
        "UPDATE raw.gridwatch_readings SET timestamp = timestamp + INTERVAL 4 HOUR "
        "WHERE timestamp < TIMESTAMPTZ '2026-08-01 00:00:00+00' "
        "AND _dlt_load_id::DOUBLE < 1790000000",
    ),
    # raw.ieso_generation (loaded straight from IESO) now covers every hour 2010-present and
    # takes priority in staging. The old-repo history is incomplete and, after the earlier
    # fixed-offset conversion, an hour late in summer. Only dropped once the new table is full.
    "drop_ieso_historical": (
        "ieso_generation_historical",
        "DROP TABLE raw.ieso_generation_historical",
        "SELECT count(*) >= 140000 FROM raw.ieso_generation",
    ),
}


def apply(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute("CREATE TABLE IF NOT EXISTS raw._fixes (name VARCHAR PRIMARY KEY)")
    done = {r[0] for r in con.execute("SELECT name FROM raw._fixes").fetchall()}
    for name, (table, sql, *pre) in FIXES.items():
        if name in done:
            print(f"  {name}: already applied")
            continue
        exists = con.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = 'raw' AND table_name = ?", [table]
        ).fetchone()
        if exists and pre:
            try:
                ok = bool(con.execute(pre[0]).fetchone()[0])
            except duckdb.Error:
                ok = False
            if not ok:
                print(f"  {name}: precondition not met — left unapplied")
                continue
        if exists:
            before = con.execute(f"SELECT count(*) FROM raw.{table}").fetchone()[0] \
                if not sql.startswith("DROP") else None
            con.execute(sql)
            if before is None:
                print(f"  {name}: applied")
            else:
                after = con.execute(f"SELECT count(*) FROM raw.{table}").fetchone()[0]
                print(f"  {name}: changed {abs(before - after)} row(s) removed" if after != before
                      else f"  {name}: applied")
        con.execute("INSERT INTO raw._fixes VALUES (?)", [name])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="ontario_grid.duckdb")
    args = parser.parse_args()
    con = duckdb.connect(args.db)
    try:
        apply(con)
    finally:
        con.close()
