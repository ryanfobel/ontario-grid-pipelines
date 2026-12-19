#!/usr/bin/env python3
"""Physical, citable emission factors for Ontario gas plants from ECCC's GHGRP.

ECCC's Greenhouse Gas Reporting Program publishes every facility's reported annual
emissions (tonnes CO2e, direct combustion; biogenic CO2 is excluded). Dividing by the
facility's annual output from IESO gives a *measured* factor (t CO2e/MWh) that does not
depend on Gridwatch's method.

    python scripts/ghgrp_factors.py --db ontario_grid.duckdb            # downloads the data
    python scripts/ghgrp_factors.py --db ontario_grid.duckdb --csv path/to/bulk.csv

Source: Environment and Climate Change Canada, "Greenhouse Gas Reporting Program (GHGRP) -
Greenhouse Gas (GHG) Emissions Data by Facility", Open Government Licence - Canada,
https://open.canada.ca/data/en/dataset/a8ba14b7-7f23-462a-bdbb-83b0ef629823

Facilities are matched to IESO plants by name; FACILITY_ALIASES covers the ones names alone
cannot resolve and anything unmatched is listed. Caveat: for cogeneration plants the reported
emissions also cover steam sold to a host, so the factor overstates electricity-only intensity.
"""
from __future__ import annotations

import argparse
import re
import urllib.parse
import urllib.request
from pathlib import Path

import duckdb
import pandas as pd

DATA_MART = "https://data-donnees.az.ec.gc.ca/api/file?path="
BULK_PATH = ("/substances/monitor/greenhouse-gas-reporting-program-ghgrp-facility-greenhouse-gas-"
             "ghg-data/PDGES-GHGRP-GHGEmissionsGES-2004-Present.csv")
BULK_URL = DATA_MART + urllib.parse.quote(BULK_PATH, safe="")

# GHGRP facility name fragment (letters/digits only, upper case) -> IESO facility key.
# Names alone cannot resolve these (IESO uses station codes like "...GS"/"...CGS").
FACILITY_ALIASES = {
    "GOREWAY": "SITHEGOREWAY",
    "HALTONHILLS": "HALTONHILLSLT",
    "STCLAIRENERGY": "STCLAIRCGS",
    "THOROLD": "THOROLDCGS",
    "YORKENERGY": "YORKCGS",
    "COCHRANEGENERATING": "COCHRANECGS",
    "KAPUSKASING": "KAPGS",
    "NIPIGON": "NIPIGONGS",
    "NORTHBAYPOWER": "NORTHBAYGS",
    "TUNISPOWER": "TUNISGS",
    "KIRKLANDLAKE": "NPKIRKLAND",
    "SARNIAREGIONALCOGENERATION": "TASARNIA",
    "WINDSORESSEXCOGENERATION": "TAWINDSOR",
    "OTTAWAHEALTHSCIENCES": "TAOHSC",
    "EASTWINDSORCOGENERATION": "EASTWINDSOR",
    "WHITBYCOGENERATION": "WHITBYCGS",
    "NORTHBAY": "NORTHBAYGS",
}
FULL_YEAR_HOURS = 8000      # only years IESO reports (almost) completely are used
MIN_MWH = 20_000            # below this a plant's reported tonnes are dominated by non-generation use
KEEP = {"GHGRP ID No.": "ghgrp_id", "Reference Year": "year", "Facility Name": "name",
        "Facility Province or Territory": "province", "Facility NAICS Code": "naics",
        "Total Emissions (tonnes CO2e)": "tco2e"}


def norm(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(s).upper())


def ieso_facility(generator: str) -> str:
    """IESO unit name -> facility key: strip a trailing ``-G1``/``-1`` style unit suffix."""
    name = generator.strip()
    while True:                       # NPKIRKLAND-G1-G5, HALTONHILLS-LT.G3, SITHE GOREWAY-G11, FOO-2
        stripped = re.sub(r"([-.\s]G\d+|[-\s]\d+)$", "", name)
        if stripped == name:
            return norm(name)
        name = stripped


def download(dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    urllib.request.urlretrieve(BULK_URL, dest)
    return dest


def load_ghgrp(csv_path: Path) -> pd.DataFrame:
    """Ontario fossil-fuel electricity facilities (NAICS 2211xx) from the bulk file."""
    df = pd.read_csv(csv_path, encoding="utf-8-sig", low_memory=False)
    df = df.rename(columns=lambda c: c.split(" / ")[0].strip())      # bilingual headers
    df = df.rename(columns=KEEP)[list(KEEP.values())]
    df = df[df["province"].astype(str).str.contains(r"Ontario|^ON$", case=False, regex=True)
            & df["naics"].astype(str).str.startswith("2211")]
    return df.drop_duplicates(["ghgrp_id", "year"], keep="last")


def match_facility(name: str, ieso_keys: set[str]) -> tuple[str | None, str]:
    """(IESO facility key, how it matched) for a GHGRP facility name."""
    n = norm(name)
    for frag, key in FACILITY_ALIASES.items():
        if frag in n and key in ieso_keys:
            return key, "alias"
    hits = [k for k in ieso_keys if len(k) >= 5 and k in n]
    return (max(hits, key=len), "name") if hits else (None, "")


def annual_output(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """IESO gas output per (facility key, Eastern calendar year) with the hours covered."""
    con.execute("SET TimeZone = 'UTC'")
    df = con.execute("""
        select generator, year(timestamp at time zone 'America/Toronto') as year,
               sum(output_mw) as mwh, count(distinct timestamp) as n_hours
        from raw.ieso_gas_output group by 1, 2""").df()
    df["key"] = df["generator"].map(ieso_facility)
    return df.groupby(["key", "year"], as_index=False).agg(
        mwh=("mwh", "sum"), n_hours=("n_hours", "max"))


def factors(ghgrp: pd.DataFrame, output: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    keys = set(output["key"])
    matches = ghgrp["name"].map(lambda n: match_facility(n, keys))
    ghgrp = ghgrp.assign(key=[m[0] for m in matches], matched_by=[m[1] for m in matches])
    unmatched = sorted(ghgrp.loc[ghgrp["key"].isna(), "name"].unique())
    m = ghgrp.dropna(subset=["key"]).merge(output, on=["key", "year"])
    m = m[(m["n_hours"] >= FULL_YEAR_HOURS) & (m["mwh"] >= MIN_MWH)].copy()
    m["t_per_mwh"] = m["tco2e"] / m["mwh"]
    cols = ["key", "ghgrp_id", "name", "matched_by", "year", "tco2e", "mwh", "t_per_mwh"]
    return m[cols].sort_values(["key", "year"]), unmatched


SEED = Path(__file__).resolve().parent.parent / "transform" / "seeds" / "emission_factors_ghgrp.csv"


def unit_seed(table: pd.DataFrame, generators: list[str]) -> pd.DataFrame:
    """One row per (IESO generator unit, year): every unit of a facility shares its factor."""
    units = pd.DataFrame({"generator": generators})
    units["key"] = units["generator"].map(ieso_facility)
    out = units.merge(table, on="key")
    out = out.rename(columns={"key": "facility_key", "name": "ghgrp_facility_name",
                              "tco2e": "tco2e_facility", "mwh": "mwh_facility",
                              "t_per_mwh": "t_co2e_per_mwh"})
    out["tco2e_facility"] = out["tco2e_facility"].round(1)
    out["mwh_facility"] = out["mwh_facility"].round(1)
    out["t_co2e_per_mwh"] = out["t_co2e_per_mwh"].round(4)
    cols = ["generator", "facility_key", "ghgrp_id", "ghgrp_facility_name", "year",
            "tco2e_facility", "mwh_facility", "t_co2e_per_mwh", "matched_by"]
    return out[cols].sort_values(["generator", "year"]).reset_index(drop=True)


def summarise(table: pd.DataFrame, since: int = 2020) -> pd.DataFrame:
    """Per facility: median/min/max factor and how much it moves year to year (from ``since``)."""
    t = table[table["year"] >= since].groupby("key")["t_per_mwh"]
    out = t.agg(median="median", low="min", high="max", years="count")
    out["spread_pct"] = 100 * (out["high"] - out["low"]) / out["median"]
    return out.sort_values("median")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--db", default="ontario_grid.duckdb")
    ap.add_argument("--csv", type=Path, help="bulk GHGRP CSV (downloaded to a temp dir if omitted)")
    ap.add_argument("--out", type=Path, help="write the per-facility-year table to this CSV")
    ap.add_argument("--write-seed", action="store_true",
                    help=f"write the per-generator seed used by dbt ({SEED.name})")
    args = ap.parse_args()
    csv = args.csv or download(Path("/tmp/ghgrp") / "GHGRP-2004-Present.csv")
    con = duckdb.connect(args.db, read_only=True)
    table, unmatched = factors(load_ghgrp(csv), annual_output(con))
    generators = [r[0] for r in con.execute(
        "select distinct generator from raw.ieso_gas_output order by 1").fetchall()]
    con.close()
    pd.options.display.float_format = "{:,.3f}".format
    print(table.pivot(index="key", columns="year", values="t_per_mwh").to_string())
    print("\nsince 2020 (t CO2e/MWh):")
    print(summarise(table).to_string())
    if unmatched:
        print("\nNOT matched to an IESO plant (add to FACILITY_ALIASES if they are gas plants):",
              *unmatched, sep="\n  ")
    if args.out:
        table.to_csv(args.out, index=False)
    if args.write_seed:
        seed = unit_seed(table, generators)
        seed.to_csv(SEED, index=False)
        print(f"\nwrote {len(seed)} rows ({seed['generator'].nunique()} units, "
              f"{seed['year'].min()}-{seed['year'].max()}) to {SEED}")


if __name__ == "__main__":
    main()
