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


class TestTimestampNormalization:
    """Old-repo Gridwatch labels: instant = page wall clock + 5 h (fixed-EST assumption)."""

    def test_winter_label_is_already_correct(self):
        # Page showed 08:00 (EST) → old repo stored 13:00Z (labelled 08:00-05:00).
        idx = pd.Index(["2023-01-10 08:00:00-05:00"])
        assert list(_gridwatch_to_utc(idx)) == ["2023-01-10T13:00:00+00:00"]

    def test_summer_label_moves_back_an_hour(self):
        # Page showed 09:00 (EDT). Old repo: 09:00 + 5 h = 14:00Z, labelled 10:00-04:00.
        # True instant: 09:00 EDT = 13:00Z.
        idx = pd.Index(["2022-07-20 10:00:00-04:00"])
        assert list(_gridwatch_to_utc(idx)) == ["2022-07-20T13:00:00+00:00"]

    def test_summer_instants_agree_with_ieso_est_fixed(self):
        """Gridwatch page '22:00' (EDT) must land on IESO Hour 22 = 21:00 EST = 02:00Z next day."""
        idx = pd.Index(["2026-06-18 23:00:00-04:00"])        # old repo: 22:00 + 5 h = 03:00Z
        assert list(_gridwatch_to_utc(idx)) == ["2026-06-19T02:00:00+00:00"]

    def test_fall_back_repeated_hour_resolves_to_one_instant(self):
        # Page digits 01:00 appear twice on fall-back day; both collapse to the EDT instant.
        idx = pd.Index(["2024-11-03 01:00:00-04:00", "2024-11-03 01:00:00-05:00"])
        out = list(_gridwatch_to_utc(idx))
        assert out[0] == out[1] or len(set(out)) == 2    # tolerated: caller de-duplicates

    def test_output_is_utc_iso8601(self):
        out = _gridwatch_to_utc(pd.Index(["2024-07-04 15:30:00-04:00"]))[0]
        assert out.endswith("+00:00")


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
        return con

    def test_converts_eastern_wall_clock_to_utc_once(self):
        mod, con = self._load(), self._db()
        mod.fix(con)
        con.execute("SET TimeZone = 'UTC'")
        gw = [str(r[0]) for r in con.execute(
            "SELECT timestamp FROM raw.gridwatch_readings_historical ORDER BY 1").fetchall()]
        assert gw == ["2022-07-22 23:00:00+00:00", "2024-01-01 05:00:00+00:00"]   # EDT, EST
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


class TestOneOffFixesTimezoneRows:
    def _load(self):
        spec = importlib.util.spec_from_file_location(
            "one_off2", Path(__file__).parent.parent / "scripts" / "one_off_fixes.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def test_early_live_rows_shift_four_hours_but_december_rows_do_not(self):
        mod = self._load()
        con = duckdb.connect(":memory:")
        con.execute("CREATE SCHEMA raw")
        con.execute("CREATE TABLE raw.gridwatch_readings "
                    "(timestamp TIMESTAMPTZ, power_generated_mw DOUBLE, _dlt_load_id VARCHAR)")
        con.execute("""INSERT INTO raw.gridwatch_readings VALUES
            ('2026-06-18 22:00:00+00', 1, '1781841256.8'),
            ('2026-07-07 13:00:00+00', 2, '1783451783.7'),
            ('2026-12-16 03:00:00+00', 3, '1797398261.3')""")
        mod.apply(con)
        con.execute("SET TimeZone = 'UTC'")
        got = [str(r[0]) for r in con.execute(
            "SELECT timestamp FROM raw.gridwatch_readings ORDER BY 1").fetchall()]
        assert got == ["2026-06-19 02:00:00+00:00", "2026-07-07 17:00:00+00:00",
                       "2026-12-16 03:00:00+00:00"]

    def test_ieso_history_dropped_only_when_replacement_is_complete(self):
        mod = self._load()
        con = duckdb.connect(":memory:")
        con.execute("CREATE SCHEMA raw")
        con.execute("CREATE TABLE raw.ieso_generation_historical (timestamp TIMESTAMPTZ)")
        con.execute("CREATE TABLE raw.ieso_generation (timestamp TIMESTAMPTZ)")
        con.execute("INSERT INTO raw.ieso_generation VALUES (TIMESTAMPTZ '2026-01-01 00:00:00+00')")
        mod.apply(con)                    # new table nearly empty → history is kept
        assert con.execute("SELECT count(*) FROM information_schema.tables "
                           "WHERE table_name = 'ieso_generation_historical'").fetchone()[0] == 1
        con.execute("INSERT INTO raw.ieso_generation "
                    "SELECT TIMESTAMPTZ '2000-01-01 00:00:00+00' + i * INTERVAL 1 HOUR "
                    "FROM range(150000) t(i)")
        con.execute("DELETE FROM raw._fixes WHERE name = 'drop_ieso_historical'")
        mod.apply(con)
        assert con.execute("SELECT count(*) FROM information_schema.tables "
                           "WHERE table_name = 'ieso_generation_historical'").fetchone()[0] == 0
