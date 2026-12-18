# ontario-grid-pipelines

dlt + dbt pipelines for Ontario electricity grid data. Replaces the CSV-commit
approach in [ontario-grid-data](https://github.com/ryanfobel/ontario-grid-data)
with a proper extraction layer (dlt) and transform layer (dbt), storing
everything in a single DuckDB file.

## Architecture

```
Sources                 Extract (dlt)          Store       Transform (dbt)
──────────────────────  ─────────────────────  ──────────  ───────────────
IESO fuel-mix CSV   ──► pipelines/ieso/     ──►           ──► staging/
gridwatch.ca        ──► pipelines/gridwatch/ ──► DuckDB   ──► marts/
OEB rates HTML      ──► pipelines/oeb/      ──►           ──► fct_*
```

The DuckDB file lives on an orphan `data` branch (single-commit force-push on
each CI run — no history accumulates).

## Quickstart

```bash
pixi install
pixi run pipeline                                   # run all sources + dbt
pixi run python pipeline.py --sources ieso --skip-dbt   # one source only
pixi run python pipeline.py --full-refresh              # replace all data
```

## One-time historical migration

```bash
python scripts/migrate_historical.py \
  --data-dir /path/to/ontario-grid-data/data
```

## CO2e estimates for hours Gridwatch lacks

Gridwatch has gaps (and no history before Oct 2021). `fct_co2_intensity` fills them with an
estimate from IESO gas-plant output (`raw.ieso_gas_output`, loaded by
`pipelines/ieso/gas_output.py`) times per-plant emission factors (the `gas_emission_factors`
dbt seed). `co2e_source` says which value you have (`gridwatch` or `estimated`); Gridwatch's
own values are never overwritten, and `co2e_intensity_final_gco2_per_kwh` combines the two.

The factors are fitted to **Gridwatch's published emissions** (`python scripts/fit_emission_factors.py`),
so the estimate extends Gridwatch's series rather than measuring physical emissions. Gridwatch
ignores some newer plants (e.g. Napanee); those are flagged `gridwatch_ignores_plant`. Fit quality
(R² 0.9999, held-out error ~0.16%, intensity error ~0.3 g/kWh) is in `gas_emission_factors_fit`.
Refit when dbt warns that a gas plant has no factor.

## Project layout

```
pipelines/
├── ieso/       IESO hourly fuel-mix CSV (2019–present)
├── gridwatch/  gridwatch.ca Selenium scraper (CO2 intensity)
└── oeb/        OEB electricity rates HTML scraper

transform/
├── models/staging/   clean + cast raw dlt tables
└── models/marts/     fct_grid_generation, fct_co2_intensity

scripts/
└── migrate_historical.py   one-time CSV → DuckDB backfill

.github/workflows/pipeline.yml   daily CI + orphan data branch push
```

## Status

- [x] IESO fuel-mix source (incremental, CSV 2019+)
- [x] gridwatch.ca source (Selenium/Chrome, scrapes live.gridwatch.ca)
- [x] OEB rates source (BeautifulSoup, historical electricity rates in long format)
- [ ] Pre-2019 IESO backfill (Excel files via migrate_historical.py)
