"""Tests for the direct-to-DuckDB gas plant output loader."""
import datetime as dt
from pathlib import Path
from unittest.mock import MagicMock, patch

import duckdb
import pytest

from pipelines.ieso import gas_output
from pipelines.ieso.source import read_monthly_report

FIXTURE = Path(__file__).parent / "fixtures" / "ieso_gen_output_capability_month_sample.csv"


@pytest.fixture(autouse=True)
def _clear_cache():
    read_monthly_report.cache_clear()
    yield
    read_monthly_report.cache_clear()


def _report(text):
    resp = MagicMock(ok=True, text=text, status_code=200)
    resp.raise_for_status = lambda: None
    return patch("pipelines.ieso.source.requests.get", return_value=resp)


class TestGasRows:
    def test_only_gas_plants_in_long_format(self):
        with _report(FIXTURE.read_text()):
            rows = gas_output.gas_rows(2025, 1)
        assert set(rows.generator) == {"HALTONHILLS-LT.G3"}    # fixture's only gas plant
        assert len(rows) == 48
        assert list(rows.columns) == ["timestamp", "generator", "output_mw"]

    def test_hour_ending_est_becomes_utc_hour_start(self):
        with _report(FIXTURE.read_text()):
            rows = gas_output.gas_rows(2025, 1)
        assert str(rows.timestamp.iloc[0]) == "2025-01-01 05:00:00+00:00"    # Hour 1 = 00:00 EST
        assert str(rows.timestamp.iloc[23]) == "2025-01-02 04:00:00+00:00"   # Hour 24

    def test_blank_cells_are_dropped_not_zeroed(self):
        lines = FIXTURE.read_text().splitlines()
        header = lines[3].split(",")
        hour24 = header.index("Hour 24")
        patched = lines[:4]
        for ln in lines[4:]:
            f = ln.split(",")
            if f[2] == "GAS" and f[3] == "Output":
                f[hour24] = ""
            patched.append(",".join(f))
        with _report("\n".join(patched)):
            rows = gas_output.gas_rows(2025, 1)
        assert len(rows) == 46

    def test_unavailable_month_returns_empty_frame(self):
        import requests
        with patch("pipelines.ieso.source.requests.get") as get:
            resp = MagicMock(status_code=403)
            resp.raise_for_status.side_effect = requests.HTTPError(response=resp)
            get.return_value = resp
            rows = gas_output.gas_rows(2025, 1)
        assert rows.empty and list(rows.columns) == ["timestamp", "generator", "output_mw"]


class TestLoad:
    def _load(self, db, **kw):
        with _report(FIXTURE.read_text()):
            return gas_output.load_gas_output(str(db), **kw)

    def test_load_is_idempotent(self, tmp_path):
        db = tmp_path / "t.duckdb"
        kw = dict(start=dt.date(2025, 1, 1), end=dt.date(2025, 1, 31))
        assert self._load(db, **kw) == 48
        assert self._load(db, **kw) == 48
        con = duckdb.connect(str(db), read_only=True)
        assert con.execute("SELECT count(*) FROM raw.ieso_gas_output").fetchone()[0] == 48

    def test_reloading_a_month_does_not_touch_neighbouring_months(self, tmp_path):
        """A month's rows run 00:00 EST on the 1st .. 23:00 EST on its last day."""
        db = tmp_path / "t.duckdb"
        con = duckdb.connect(str(db))
        con.execute("CREATE SCHEMA raw")
        con.execute("CREATE TABLE raw.ieso_gas_output (timestamp TIMESTAMPTZ NOT NULL, "
                    "generator VARCHAR NOT NULL, output_mw DOUBLE)")
        con.execute("INSERT INTO raw.ieso_gas_output VALUES "
                    "(TIMESTAMPTZ '2025-01-31 23:00:00-05:00', 'X', 1), "   # last hour of Jan
                    "(TIMESTAMPTZ '2025-02-01 00:00:00-05:00', 'X', 2), "   # first hour of Feb
                    "(TIMESTAMPTZ '2024-12-31 23:00:00-05:00', 'X', 3)")    # last hour of Dec
        con.close()
        self._load(db, start=dt.date(2025, 1, 1), end=dt.date(2025, 1, 31))   # reload January only
        con = duckdb.connect(str(db), read_only=True)
        kept = sorted(r[0] for r in con.execute(
            "SELECT output_mw FROM raw.ieso_gas_output WHERE generator = 'X'").fetchall())
        assert kept == [2.0, 3.0]      # January's stale row replaced; Dec and Feb untouched

    def test_resumes_from_last_loaded_month(self, tmp_path):
        db = tmp_path / "t.duckdb"
        self._load(db, start=dt.date(2025, 1, 1), end=dt.date(2025, 1, 31))
        con = duckdb.connect(str(db))
        assert gas_output._start_month(con, None) == dt.date(2025, 1, 1)
        con.close()
        assert gas_output._start_month(duckdb.connect(str(tmp_path / "empty.duckdb")), None) \
            == gas_output.FIRST_MONTH

    def test_failed_month_leaves_existing_rows(self, tmp_path):
        import requests
        db = tmp_path / "t.duckdb"
        kw = dict(start=dt.date(2025, 1, 1), end=dt.date(2025, 1, 31))
        self._load(db, **kw)
        read_monthly_report.cache_clear()
        with patch("pipelines.ieso.source.requests.get") as get:
            resp = MagicMock(status_code=403)
            resp.raise_for_status.side_effect = requests.HTTPError(response=resp)
            get.return_value = resp
            assert gas_output.load_gas_output(str(db), **kw) == 0
        con = duckdb.connect(str(db), read_only=True)
        assert con.execute("SELECT count(*) FROM raw.ieso_gas_output").fetchone()[0] == 48


class TestPipelineWiring:
    def test_gas_loader_runs_even_when_fuel_totals_are_fresh(self, tmp_path, monkeypatch):
        import pipeline
        monkeypatch.setattr(pipeline, "DB_PATH", str(tmp_path / "t.duckdb"))
        monkeypatch.setattr(pipeline, "is_fresh", lambda name: True)
        calls = []
        monkeypatch.setattr(pipeline, "load_gas_output", lambda db, start=None: calls.append(start))
        pipeline.run_dlt(["ieso"])
        assert calls == [None]            # table missing -> not fresh -> loader invoked

    def test_gas_loader_skipped_when_table_is_fresh(self, tmp_path, monkeypatch):
        import pipeline
        db = tmp_path / "t.duckdb"
        con = duckdb.connect(str(db))
        con.execute("CREATE SCHEMA raw")
        con.execute("CREATE TABLE raw.ieso_gas_output (timestamp TIMESTAMPTZ, generator VARCHAR, output_mw DOUBLE)")
        con.execute("INSERT INTO raw.ieso_gas_output VALUES (now(), 'X', 1)")
        con.close()
        monkeypatch.setattr(pipeline, "DB_PATH", str(db))
        monkeypatch.setattr(pipeline, "is_fresh", lambda name: True)
        calls = []
        monkeypatch.setattr(pipeline, "load_gas_output", lambda db, start=None: calls.append(start))
        pipeline.run_dlt(["ieso"])
        assert calls == []
