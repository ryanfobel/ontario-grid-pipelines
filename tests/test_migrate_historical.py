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
_to_eastern_naive = _mod._to_eastern_naive


def _normalize_gridwatch_index(idx):
    """Delegates to the real migration helper."""
    return _to_eastern_naive(idx)


class TestGridwatchTimestampNormalization:
    def test_offsets_resolve_to_eastern_wall_clock(self):
        idx = pd.Index([
            "2023-03-12 01:00:00-05:00",  # EST
            "2023-03-12 03:00:00-04:00",  # EDT (after spring-forward)
        ])
        assert list(_normalize_gridwatch_index(idx)) == [
            "2023-03-12T01:00:00", "2023-03-12T03:00:00",
        ]

    def test_summer_offset_not_converted_to_utc(self):
        idx = pd.Index(["2022-07-22 19:00:00-04:00"])
        assert _normalize_gridwatch_index(idx)[0] == "2022-07-22T19:00:00"

    def test_utc_input_converted_to_eastern(self):
        idx = pd.Index(["2024-01-01 05:00:00+00:00"])
        assert _normalize_gridwatch_index(idx)[0] == "2024-01-01T00:00:00"

    def test_output_is_naive_iso8601(self):
        result = _normalize_gridwatch_index(pd.Index(["2024-07-04 15:30:00-04:00"]))
        assert result[0] == "2024-07-04T15:30:00"
        assert "+" not in result[0] and "Z" not in result[0]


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

    def test_converts_utc_clock_to_eastern_once(self):
        mod = self._load()
        con = duckdb.connect(":memory:")
        con.execute("CREATE SCHEMA raw")
        con.execute("CREATE TABLE raw.gridwatch_readings_historical (timestamp TIMESTAMP, v DOUBLE)")
        con.execute("""INSERT INTO raw.gridwatch_readings_historical VALUES
            ('2022-07-22 23:00:00', 1), ('2024-01-01 05:00:00', 2),
            ('2024-11-03 05:00:00', 3), ('2024-11-03 06:00:00', 4)""")  # last two: fall-back
        mod.fix(con)
        got = [str(r[0]) for r in con.execute(
            "SELECT timestamp FROM raw.gridwatch_readings_historical ORDER BY 1").fetchall()]
        assert got == ["2022-07-22 19:00:00", "2024-01-01 00:00:00", "2024-11-03 01:00:00"]
        mod.fix(con)  # second run is a no-op
        assert con.execute(
            "SELECT count(*) FROM raw.gridwatch_readings_historical").fetchone()[0] == 3
