"""Tests for scripts/ghgrp_factors.py (GHGRP reported emissions / IESO output)."""
import importlib.util
from pathlib import Path

import duckdb
import pandas as pd
import pytest

_spec = importlib.util.spec_from_file_location(
    "ghgrp_factors", Path(__file__).parent.parent / "scripts" / "ghgrp_factors.py")
gf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gf)

# Bilingual headers exactly as ECCC's bulk file ("English / Français").
COLS = ["GHGRP ID No. / No d'identification du PDGES", "Reference Year / Année de référence",
        "Facility Name / Nom de l'installation",
        "Facility Province or Territory / Province ou territoire de l'installation",
        "Facility NAICS Code / Code SCIAN de l'installation",
        "Total Emissions (tonnes CO2e) / Émissions totales (tonnes éq. CO2) - excl. CO2bi"]


def _bulk(tmp_path, rows):
    df = pd.DataFrame(rows, columns=COLS)
    p = tmp_path / "bulk.csv"
    df.to_csv(p, index=False, encoding="utf-8-sig")
    return p


def _db(tmp_path, units, years=(2022,), mw=100.0):
    """IESO output: every hour of the given years, constant ``mw`` per unit."""
    frames = []
    for u in units:
        for y in years:
            ts = pd.date_range(f"{y}-01-01 05:00", f"{y + 1}-01-01 04:00", freq="h", tz="UTC")
            frames.append(pd.DataFrame({"timestamp": ts, "generator": u, "output_mw": mw}))
    data = pd.concat(frames)
    con = duckdb.connect(str(tmp_path / "t.duckdb"))
    con.execute("CREATE SCHEMA raw")
    con.register("d", data)
    con.execute("CREATE TABLE raw.ieso_gas_output AS SELECT * FROM d")
    return con


@pytest.mark.parametrize("unit,key", [
    ("NAPANEE-G1", "NAPANEE"), ("SITHE GOREWAY-G11", "SITHEGOREWAY"),
    ("HALTONHILLS-LT.G3", "HALTONHILLSLT"), ("BRIGHTON BEACH", "BRIGHTONBEACH"),
    ("NPKIRKLAND-G1-G5", "NPKIRKLAND"), ("EAST WINDSOR-G2", "EASTWINDSOR"),
])
def test_unit_suffixes_collapse_to_a_facility_key(unit, key):
    assert gf.ieso_facility(unit) == key


def test_match_by_name_and_alias():
    keys = {"NAPANEE", "SITHEGOREWAY", "PORTLANDS", "BRIGHTONBEACH", "HALTONHILLSLT"}
    assert gf.match_facility("Napanee Generating Station", keys) == ("NAPANEE", "name")
    assert gf.match_facility("Goreway Power Station", keys) == ("SITHEGOREWAY", "alias")
    assert gf.match_facility("Halton Hills Generating Station", keys) == ("HALTONHILLSLT", "alias")
    assert gf.match_facility("Acme Widgets", keys) == (None, "")


def test_bulk_loader_keeps_only_ontario_electricity(tmp_path):
    p = _bulk(tmp_path, [
        ["G1", 2022, "Napanee Generating Station", "Ontario", 221112, 794811.0],
        ["G2", 2022, "Some Paper Mill", "Ontario", 322121, 5.0],
        ["G3", 2022, "Alberta Gas Plant", "Alberta", 221112, 5.0],
    ])
    out = gf.load_ghgrp(p)
    assert list(out["name"]) == ["Napanee Generating Station"]
    assert list(out["tco2e"]) == [794811.0]


def test_factor_is_reported_tonnes_over_ieso_mwh(tmp_path):
    con = _db(tmp_path, ["NAPANEE-G1", "NAPANEE-G2"], years=(2022,), mw=100.0)
    mwh = 2 * 100.0 * 8760
    p = _bulk(tmp_path, [["G1", 2022, "Napanee Generating Station", "Ontario", 221112, 0.4 * mwh]])
    table, unmatched = gf.factors(gf.load_ghgrp(p), gf.annual_output(con))
    assert not unmatched
    assert table["t_per_mwh"].iloc[0] == pytest.approx(0.4)


def test_partial_years_and_tiny_plants_are_excluded(tmp_path):
    con = duckdb.connect(str(tmp_path / "p.duckdb"))
    con.execute("CREATE SCHEMA raw")
    con.execute("CREATE TABLE raw.ieso_gas_output AS SELECT "
                "TIMESTAMPTZ '2019-07-01 05:00:00+00' + i * INTERVAL 1 HOUR AS timestamp, "
                "'NAPANEE-G1' AS generator, 100.0 AS output_mw FROM range(3000) t(i)")
    p = _bulk(tmp_path, [["G1", 2019, "Napanee Generating Station", "Ontario", 221112, 109600.0]])
    table, _ = gf.factors(gf.load_ghgrp(p), gf.annual_output(con))
    assert table.empty                                   # 3000 h is not a full year
    con2 = _db(tmp_path, ["NIPIGONGS"], years=(2022,), mw=0.5)   # full year but ~4 GWh
    p2 = _bulk(tmp_path, [["G9", 2022, "Nipigon Power Plant", "Ontario", 221112, 947000.0]])
    table2, _ = gf.factors(gf.load_ghgrp(p2), gf.annual_output(con2))
    assert table2.empty                                  # would otherwise give ~216 t/MWh


def test_summary_reports_year_to_year_spread(tmp_path):
    t = pd.DataFrame({"key": ["A"] * 3 + ["B"] * 3, "year": [2020, 2021, 2022] * 2,
                      "t_per_mwh": [0.38, 0.39, 0.38, 1.0, 2.0, 1.5]})
    s = gf.summarise(t, since=2020)
    assert s.loc["A", "spread_pct"] < 5 and s.loc["B", "spread_pct"] > 50


def test_unit_seed_gives_every_unit_of_a_facility_its_factor():
    table = pd.DataFrame({"key": ["NAPANEE"], "ghgrp_id": ["G12145"], "name": ["Napanee Generating Station"],
                          "matched_by": ["name"], "year": [2024], "tco2e": [1471876.538],
                          "mwh": [3797260.04], "t_per_mwh": [0.38760123]})
    seed = gf.unit_seed(table, ["NAPANEE-G1", "NAPANEE-G2", "NAPANEE-G3", "PORTLANDS-G1"])
    assert list(seed["generator"]) == ["NAPANEE-G1", "NAPANEE-G2", "NAPANEE-G3"]   # Portlands has no factor
    assert set(seed["t_co2e_per_mwh"]) == {0.3876}
    assert list(seed.columns)[:2] == ["generator", "facility_key"]
