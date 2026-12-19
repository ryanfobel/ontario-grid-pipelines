"""Tests for scripts/slim_db.py (drop unused objects, compact the DuckDB file)."""
import importlib.util
from pathlib import Path

import duckdb

_spec = importlib.util.spec_from_file_location(
    "slim_db", Path(__file__).parent.parent / "scripts" / "slim_db.py")
slim_db = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(slim_db)


def _make_db(path):
    con = duckdb.connect(str(path))
    for schema in ("raw", "raw_staging", "main_staging", "main_marts", "main_reference",
                   "main_dbt_test__audit"):
        con.execute(f"CREATE SCHEMA {schema}")
    con.execute("CREATE TABLE raw.t AS SELECT i AS k, i * 2.0 AS v FROM range(1000) t(i)")
    con.execute("CREATE TABLE raw_staging.t AS SELECT * FROM raw.t")                 # dlt leftovers
    con.execute("CREATE TABLE main.fct_old AS SELECT * FROM raw.t")                  # stale
    con.execute("CREATE VIEW main.stg_old AS SELECT * FROM raw.t")                   # stale
    con.execute("CREATE VIEW main_staging.stg_t AS SELECT k, v FROM raw.t")
    con.execute("CREATE TABLE main_marts.fct_t AS SELECT * FROM main_staging.stg_t")
    con.execute("CREATE TABLE main_reference.seed AS SELECT 1 AS a")
    con.execute("CREATE TABLE main_dbt_test__audit.failures AS SELECT 1 AS x WHERE false")
    con.close()


def _objects(path):
    con = duckdb.connect(str(path), read_only=True)
    out = {(r[0], r[1]) for r in con.execute(
        "SELECT schema_name, table_name FROM duckdb_tables()").fetchall()}
    out |= {(r[0], r[1]) for r in con.execute(
        "SELECT schema_name, view_name FROM duckdb_views() WHERE NOT internal").fetchall()}
    con.close()
    return out


def test_drops_unused_and_keeps_everything_else(tmp_path):
    db = tmp_path / "pipe.duckdb"
    _make_db(db)
    slim_db.slim(str(db))
    assert _objects(db) == {
        ("raw", "t"), ("main_staging", "stg_t"), ("main_marts", "fct_t"),
        ("main_reference", "seed"),
    }


def test_data_and_views_survive_compaction(tmp_path):
    db = tmp_path / "pipe.duckdb"
    _make_db(db)
    slim_db.slim(str(db))
    con = duckdb.connect(str(db), read_only=True)
    assert con.execute("SELECT count(*), sum(v) FROM raw.t").fetchone() == (1000, 999000.0)
    assert con.execute("SELECT count(*) FROM main_staging.stg_t").fetchone()[0] == 1000
    assert con.execute("SELECT count(*) FROM main_marts.fct_t").fetchone()[0] == 1000


def test_is_idempotent_and_leaves_no_temp_file(tmp_path):
    db = tmp_path / "pipe.duckdb"
    _make_db(db)
    slim_db.slim(str(db))
    first = _objects(db)
    slim_db.slim(str(db))
    assert _objects(db) == first
    assert not (tmp_path / "pipe.duckdb.slim").exists()


def test_works_when_file_stem_collides_with_schema_names(tmp_path):
    """The catalog takes the file's stem as its name; e.g. a file called slim.duckdb."""
    db = tmp_path / "slim.duckdb"
    _make_db(db)
    slim_db.slim(str(db))
    assert ("raw", "t") in _objects(db)


def _file_version(path) -> int:
    """DuckDB file header: 8-byte checksum, 'DUCK', then the storage format version."""
    import struct
    head = Path(path).read_bytes()[:20]
    assert head[8:12] == b"DUCK"
    return struct.unpack("<Q", head[12:20])[0]


def test_output_uses_an_old_storage_format_even_when_duckdb_defaults_to_newest(tmp_path):
    """Regression: CI's DuckDB 2.x wrote a format that Evidence's DuckDB 1.4 could not read
    ("file version 999 ... can only read versions between 64 and 67")."""
    db = tmp_path / "pipe.duckdb"
    con = duckdb.connect(":memory:")
    con.execute("SET storage_compatibility_version = 'latest'")   # make 'newest' the default
    con.execute(f"ATTACH '{db}' AS src")
    for stmt in ("CREATE SCHEMA src.raw", "CREATE TABLE src.raw.t AS SELECT 1 AS k",
                 "CREATE SCHEMA src.raw_staging", "CREATE TABLE src.raw_staging.t AS SELECT 1 AS k"):
        con.execute(stmt)
    con.close()
    assert _file_version(db) > 67                      # the setup really is the "new" format
    slim_db.slim(str(db))
    assert _file_version(db) <= 67
