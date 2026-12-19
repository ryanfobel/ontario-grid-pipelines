{{ config(materialized='view') }}

-- Hourly emissions from gas plants using MEASURED factors: each facility's reported annual
-- emissions (ECCC GHGRP) divided by its annual IESO output, applied to that facility's hourly output.
-- Years IESO covers completely have a factor; other years use the nearest available one (combined-cycle
-- plants move only ~2-4% year to year). Units without a factor (small/unmatched plants) use that
-- year's fleet average, and are flagged in tonnes_from_fleet_fallback.
with bounds as (
    select min(year) as min_year, max(year) as max_year from {{ ref('emission_factors_ghgrp') }}
),
fleet as (
    select year, sum(tco2e_facility) / sum(mwh_facility) as fleet_t_per_mwh
    from (select distinct facility_key, year, tco2e_facility, mwh_facility
          from {{ ref('emission_factors_ghgrp') }})
    group by year
),
hourly as (
    select o.ts, o.generator, o.output_mw,
           greatest(least(extract(year from o.ts at time zone 'America/Toronto')::int, b.max_year),
                    b.min_year) as factor_year
    from {{ ref('stg_ieso_gas_output') }} o
    cross join bounds b
)
select
    h.ts,
    sum(h.output_mw * coalesce(f.t_co2e_per_mwh, fl.fleet_t_per_mwh))                    as est_emissions_tonnes,
    sum(case when f.generator is null then h.output_mw * fl.fleet_t_per_mwh else 0 end)   as tonnes_from_fleet_fallback
from hourly h
left join {{ ref('emission_factors_ghgrp') }} f
    on f.generator = h.generator and f.year = h.factor_year
left join fleet fl on fl.year = h.factor_year
group by h.ts
