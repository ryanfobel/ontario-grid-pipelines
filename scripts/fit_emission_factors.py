#!/usr/bin/env python3
"""Fit gas-plant emission factors and write the dbt seeds.

Reads the production DuckDB (raw.ieso_gas_output + main_staging.stg_gridwatch, so run
dbt first) and writes:
    transform/seeds/gas_emission_factors.csv       generator, t_co2e_per_mwh, ...
    transform/seeds/gas_emission_factors_fit.csv   one row of fit quality + provenance

Usage:
    python scripts/fit_emission_factors.py --db ontario_grid.duckdb
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

import duckdb
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analysis.emission_factors import block_holdout, fit_factors

SEEDS = Path(__file__).resolve().parent.parent / "transform" / "seeds"
HOLDOUT_BLOCKS = [("2022-02-01", "2022-03-23"), ("2022-08-01", "2022-09-20"),
                  ("2023-02-01", "2023-03-23"), ("2023-08-01", "2023-09-20"),
                  ("2024-02-01", "2024-03-23"), ("2025-02-01", "2025-03-23")]


def load(con: duckdb.DuckDBPyConnection) -> tuple[pd.DataFrame, pd.Series]:
    """Hours where Gridwatch is trustworthy and IESO reported gas output."""
    con.execute("SET TimeZone = 'UTC'")
    df = con.execute("""
        select o.timestamp as ts, o.generator, o.output_mw, g.total_emissions_tonnes as y
        from raw.ieso_gas_output o
        join main_staging.stg_gridwatch g on g.ts = o.timestamp
        where g.power_generated_mw > 0 and g.total_emissions_tonnes > 0
    """).df()
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    X = df.pivot_table(index="ts", columns="generator", values="output_mw", aggfunc="sum").fillna(0)
    y = df.groupby("ts")["y"].first().loc[X.index]
    return X, y


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="ontario_grid.duckdb")
    args = ap.parse_args()
    con = duckdb.connect(args.db, read_only=True)
    X, y = load(con)
    all_plants = [r[0] for r in con.execute(
        "select distinct generator from raw.ieso_gas_output order by 1").fetchall()]
    con.close()

    factors = fit_factors(X, y)
    pred = X.values @ factors.reindex(X.columns).values
    ss_res, ss_tot = ((y.values - pred) ** 2).sum(), ((y.values - y.mean()) ** 2).sum()
    hold = block_holdout(X, y, [(pd.Timestamp(a, tz="UTC"), pd.Timestamp(b, tz="UTC"))
                                for a, b in HOLDOUT_BLOCKS])

    SEEDS.mkdir(parents=True, exist_ok=True)
    out = pd.DataFrame({"generator": all_plants})
    out["t_co2e_per_mwh"] = out.generator.map(factors).fillna(0.0).round(4)
    out["hours_with_output"] = out.generator.map((X > 0).sum()).fillna(0).astype(int)
    # Gridwatch's emissions ignore some plants that clearly run (e.g. Napanee: forcing a normal
    # CCGT factor drops R2 from 0.9999 to 0.91). Flag them; the factors replicate Gridwatch's
    # method so filled hours stay consistent with the rest of the series, not physical truth.
    out["gridwatch_ignores_plant"] = (out.t_co2e_per_mwh < 0.05) & (out.hours_with_output >= 100)
    out.to_csv(SEEDS / "gas_emission_factors.csv", index=False)
    fit = pd.DataFrame([{
        "fitted_on": dt.date.today().isoformat(),
        "fit_start": X.index.min().date().isoformat(), "fit_end": X.index.max().date().isoformat(),
        "fit_hours": len(X), "n_plants": len(all_plants),
        "r2": round(1 - ss_res / ss_tot, 5), "mae_t": round(float(abs(y.values - pred).mean()), 2),
        "holdout_blocks": len(HOLDOUT_BLOCKS), "holdout_hours": hold["hours"],
        "holdout_mae_t": round(hold["mae_t"], 2), "holdout_mae_pct": round(hold["mae_pct"], 2),
    }])
    fit.to_csv(SEEDS / "gas_emission_factors_fit.csv", index=False)

    nz = out[out.t_co2e_per_mwh > 0]
    print(f"fit on {len(X):,} hours ({X.index.min():%Y-%m-%d} .. {X.index.max():%Y-%m-%d}), "
          f"{len(all_plants)} plants ({len(nz)} with a factor)")
    print(fit.T.to_string(header=False))
    print("Gridwatch ignores:", ", ".join(out[out.gridwatch_ignores_plant].generator) or "none")
    print(f"factors t/MWh: min {nz.t_co2e_per_mwh.min():.3f} median {nz.t_co2e_per_mwh.median():.3f} "
          f"max {nz.t_co2e_per_mwh.max():.3f}")


if __name__ == "__main__":
    main()
