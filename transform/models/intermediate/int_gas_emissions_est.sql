{{ config(materialized='view') }}

-- Estimated emissions per hour: sum over gas plants of output (MW) x factor (t CO2e/MWh).
-- Factors are fitted to *Gridwatch's* published emissions (scripts/fit_emission_factors.py),
-- so the estimate extends Gridwatch's own series rather than measuring physical emissions
-- (Gridwatch ignores some newer plants, e.g. Napanee; see the seed's gridwatch_ignores_plant).
select
    o.ts,
    sum(o.output_mw * coalesce(f.t_co2e_per_mwh, 0))                        as est_emissions_tonnes,
    sum(o.output_mw)                                                         as gas_mw_total,
    count(*) filter (where f.generator is null and o.output_mw > 0)          as gas_plants_without_factor
from {{ ref('stg_ieso_gas_output') }} o
left join {{ ref('gas_emission_factors') }} f using (generator)
group by o.ts
