{{ config(severity='warn') }}

-- The hourly measured-factor series must reproduce each year's reported GHGRP tonnes for the matched
-- plants (it is built from them), within 1%. A miss usually means IESO revised past output.
with hourly as (
    select f.year, sum(o.output_mw * f.t_co2e_per_mwh) as hourly_t
    from {{ ref('stg_ieso_gas_output') }} o
    join {{ ref('emission_factors_ghgrp') }} f
      on f.generator = o.generator
     and f.year = extract(year from o.ts at time zone 'America/Toronto')::int
    group by f.year
),
reported as (
    select year, sum(tco2e_facility) as reported_t
    from (select distinct facility_key, year, tco2e_facility from {{ ref('emission_factors_ghgrp') }})
    group by year
)
select h.year, h.hourly_t, r.reported_t, abs(h.hourly_t / r.reported_t - 1) as rel_diff
from hourly h join reported r using (year)
where abs(h.hourly_t / r.reported_t - 1) > 0.01
