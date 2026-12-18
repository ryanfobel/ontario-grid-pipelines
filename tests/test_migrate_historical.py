"""Tests for migrate_historical timestamp normalization and DuckDB insert logic."""
import importlib.util
from pathlib import Path

import duckdb
import pandas as pd

_spec = importlib.util.spec_from_file_location(
    "migrate_historical", Path(__file__).parent.parent / "scripts" / "migrate_historical.py"
)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
_gridwatch_to_utc = _mod._gridwatch_to_utc
_ieso_label_to_utc = _mod._ieso_label_to_utc


class TestTimestampNormalization:
    def test_gridwatch_offsets_resolve_to_utc(self):
        idx = pd.Index(["2023-03-12 01:00:00-05:00", "2023-03-12 03:00:00-04:00",
                        "2022-07-22 19:00:00-04:00"])
        assert list(_gridwatch_to_utc(idx)) == [
            "2023-03-12T06:00:00+00:00", "2023-03-12T07:00:00+00:00",
            "2022-07-22T23:00:00+00:00"]

    def test_gridwatch_fall_back_hours_stay_distinct(self):
        idx = pd.Index(["2024-11-03 01:00:00-04:00", "2024-11-03 01:00:00-05:00"])
        assert len(set(_gridwatch_to_utc(idx))) == 2

    def test_ieso_labels_are_est_wall_clock(self):
        # Old repo labelled summer hours with -04:00; the wall clock is really EST.
        idx = pd.Index(["2022-07-20 08:00:00-04:00", "2022-01-20 08:00:00-05:00"])
        assert list(_ieso_label_to_utc(idx)) == [
            "2022-07-20T13:00:00+00:00", "2022-01-20T13:00:00+00:00"]


class TestDuckDBInsertByName:
    def test_insert_by_name_handles_extra_table_columns(self):
        """Restored DB may have more columns than current df — BY NAME must not crash."""
        df = pd.DataFrame({
            "timestamp": ["2024-01-01T00:00:00"],
            "nuclear_mw": [1000.0],
        })
        con = duckdb.connect(":memory:")
        con.execute("CREATE SCHEMA raw")
        con.execute("""
            CREATE TABLE raw.gridwatch_readings (
                timestamp TIMESTAMP, nuclear_mw DOUBLE, extra_col DOUBLE
            )
        """)
        con.execute("""
            INSERT INTO raw.gridwatch_readings BY NAME
            SELECT timestamp::TIMESTAMP AS timestamp, * EXCLUDE (timestamp) FROM df
            WHERE timestamp::TIMESTAMP NOT IN (SELECT timestamp FROM raw.gridwatch_readings)
        """)
        row = con.execute("SELECT * FROM raw.gridwatch_readings").fetchone()
        assert row[1] == 1000.0
        assert row[2] is None  # extra_col filled with NULL


class TestFixHistoricalTimezone:
    def _load(self):
        spec = importlib.util.spec_from_file_location(
            "fix_tz", Path(__file__).parent.parent / "scripts" / "fix_historical_timezone.py"
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def _db(self):
        con = duckdb.connect(":memory:")
        con.execute("CREATE SCHEMA raw")
        con.execute("CREATE TABLE raw._fixes (name VARCHAR PRIMARY KEY)")
        con.execute("INSERT INTO raw._fixes VALUES ('tz_eastern_v1')")
        con.execute("CREATE TABLE raw.gridwatch_readings_historical (timestamp TIMESTAMP, v DOUBLE)")
        con.execute("INSERT INTO raw.gridwatch_readings_historical VALUES "
                    "('2022-07-22 19:00:00', 1), ('2024-01-01 00:00:00', 2)")
        con.execute("CREATE TABLE raw.ieso_generation_historical (timestamp TIMESTAMP, gas DOUBLE)")
        con.execute("INSERT INTO raw.ieso_generation_historical VALUES "
                    "('2022-07-20 08:00:00', 1), ('2022-01-20 08:00:00', 2)")
        return con

    def test_converts_eastern_and_est_wall_clock_to_utc_once(self):
        mod, con = self._load(), self._db()
        mod.fix(con)
        con.execute("SET TimeZone = 'UTC'")
        gw = [str(r[0]) for r in con.execute(
            "SELECT timestamp FROM raw.gridwatch_readings_historical ORDER BY 1").fetchall()]
        ie = [str(r[0]) for r in con.execute(
            "SELECT timestamp FROM raw.ieso_generation_historical ORDER BY 1").fetchall()]
        assert gw == ["2022-07-22 23:00:00+00:00", "2024-01-01 05:00:00+00:00"]   # EDT, EST
        assert ie == ["2022-01-20 13:00:00+00:00", "2022-07-20 13:00:00+00:00"]   # EST both seasons
        types = {r[0]: r[1] for r in con.execute(
            "SELECT table_name, data_type FROM information_schema.columns "
            "WHERE column_name = 'timestamp'").fetchall()}
        assert set(types.values()) == {"TIMESTAMP WITH TIME ZONE"}
        mod.fix(con)  # second run is a no-op
        assert con.execute(
            "SELECT count(*) FROM raw.gridwatch_readings_historical").fetchone()[0] == 2

    def test_result_independent_of_session_timezone(self):
        mod = self._load()
        results = []
        for tz in ("UTC", "America/Toronto", "Asia/Tokyo"):
            con = self._db()
            con.execute(f"SET TimeZone = '{tz}'")
            mod.fix(con)
            results.append(con.execute(
                "SELECT epoch(timestamp) FROM raw.gridwatch_readings_historical ORDER BY 1"
            ).fetchall())
        assert results[0] == results[1] == results[2]

    def test_unknown_convention_is_skipped(self):
        mod, con = self._load(), self._db()
        con.execute("DELETE FROM raw._fixes")
        mod.fix(con)
        assert con.execute(
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name = 'gridwatch_readings_historical' AND column_name = 'timestamp'"
        ).fetchone()[0] == "TIMESTAMP"


class TestOneOffFixes:
    def _load(self):
        spec = importlib.util.spec_from_file_location(
            "one_off", Path(__file__).parent.parent / "scripts" / "one_off_fixes.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def _db(self):
        con = duckdb.connect(":memory:")
        con.execute("CREATE SCHEMA raw")
        con.execute("CREATE TABLE raw.gridwatch_readings "
                    "(timestamp TIMESTAMPTZ, power_generated_mw DOUBLE, _dlt_load_id VARCHAR)")
        con.execute("""INSERT INTO raw.gridwatch_readings VALUES
            ('2026-12-15 12:00:00+00', 19953, '1797360008.0'),
            ('2026-12-15 17:00:00+00', 19953, '1797362570.0'),
            ('2026-12-19 04:00:00+00', 18747, '1797574854.0'),
            ('2026-12-17 22:00:00+00', 21906, '1797553033.0')""")
        return con

    def test_removes_only_targeted_rows_once(self):
        mod, con = self._load(), self._db()
        mod.apply(con)
        con.execute("SET TimeZone = 'UTC'")
        left = [str(r[0]) for r in con.execute(
            "SELECT timestamp FROM raw.gridwatch_readings ORDER BY 1").fetchall()]
        assert left == ["2026-12-15 17:00:00+00:00", "2026-12-17 22:00:00+00:00"]
        mod.apply(con)  # idempotent
        assert con.execute("SELECT count(*) FROM raw.gridwatch_readings").fetchone()[0] == 2

    def test_guard_leaves_row_with_different_totals(self):
        """If the 12:00Z row's totals differ from the 17:00Z reading, it is not the duplicate."""
        mod, con = self._load(), self._db()
        con.execute("UPDATE raw.gridwatch_readings SET power_generated_mw = 1 "
                    "WHERE timestamp = TIMESTAMPTZ '2026-12-15 12:00:00+00'")
        mod.apply(con)
        assert con.execute("SELECT count(*) FROM raw.gridwatch_readings "
                           "WHERE timestamp = TIMESTAMPTZ '2026-12-15 12:00:00+00'"
                           ).fetchone()[0] == 1
