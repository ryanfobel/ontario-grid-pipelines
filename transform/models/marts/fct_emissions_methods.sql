{{ config(materialized='table') }}

-- One hourly row with the emissions (tonnes CO2e) from each estimation method, so they can be
-- compared on the same hours. Methods and their assumptions are described on the dashboard's
-- "Emission factors & methods" page. A method is null where it has no data for that hour.
--   gridwatch          Gridwatch's published emissions (misses some hours; ignores some newer plants)
--   gridwatch_method   Gridwatch where present, else factors fitted to Gridwatch applied to IESO gas output
--   ghgrp              each gas plant's measured factor (ECCC GHGRP) x IESO hourly output
--   taf                one provincial gas intensity per year (TAF/NIR, incl. T&D losses) x gas MWh
--   ipcc_direct        generic direct factors by fuel (IPCC 2014 via Electricity Maps) x IESO fuel mix
--   ipcc_lifecycle     generic lifecycle factors by fuel x IESO fuel mix
with ipcc as (
    select
        max(case when ieso_fuel = 'gas'     and scope = 'direct'    then g_co2e_per_kwh end) as gas_d,
        max(case when ieso_fuel = 'gas'     and scope = 'lifecycle' then g_co2e_per_kwh end) as gas_l,
        max(case when ieso_fuel = 'nuclear' and scope = 'direct'    then g_co2e_per_kwh end) as nuc_d,
        max(case when ieso_fuel = 'nuclear' and scope = 'lifecycle' then g_co2e_per_kwh end) as nuc_l,
        max(case when ieso_fuel = 'hydro'   and scope = 'direct'    then g_co2e_per_kwh end) as hyd_d,
        max(case when ieso_fuel = 'hydro'   and scope = 'lifecycle' then g_co2e_per_kwh end) as hyd_l,
        max(case when ieso_fuel = 'wind'    and scope = 'direct'    then g_co2e_per_kwh end) as win_d,
        max(case when ieso_fuel = 'wind'    and scope = 'lifecycle' then g_co2e_per_kwh end) as win_l,
        max(case when ieso_fuel = 'solar'   and scope = 'direct'    then g_co2e_per_kwh end) as sol_d,
        max(case when ieso_fuel = 'solar'   and scope = 'lifecycle' then g_co2e_per_kwh end) as sol_l,
        max(case when ieso_fuel = 'biofuel' and scope = 'direct'    then g_co2e_per_kwh end) as bio_d,
        max(case when ieso_fuel = 'biofuel' and scope = 'lifecycle' then g_co2e_per_kwh end) as bio_l,
        max(case when ieso_fuel = 'other'   and scope = 'direct'    then g_co2e_per_kwh end) as oth_d,
        max(case when ieso_fuel = 'other'   and scope = 'lifecycle' then g_co2e_per_kwh end) as oth_l
    from {{ ref('emission_factors_ipcc2014') }}
),
taf as (
    select year, g_co2e_per_kwh from {{ ref('emission_factors_taf_gas') }}
),
taf_bounds as (select min(year) as lo, max(year) as hi from {{ ref('emission_factors_taf_gas') }}),
-- IESO's fuel mix is only reliable from the monthly generator reports (2019-05): before that retired
-- coal and unmapped plants fall into "other" (8-24 TWh a year), which would invent emissions.
base as (
    select g.*, extract(year from g.hour at time zone 'America/Toronto')::int as year_local
    from {{ ref('fct_grid_generation') }} g
    where g.hour >= timestamptz '2019-05-01 05:00:00+00'
)
select
    b.hour,
    b.year_local,
    b.total_mw,

    case when gw.power_generated_mw > 0 then gw.total_emissions_tonnes end                        as gridwatch_t,
    case when gw.power_generated_mw > 0 then gw.total_emissions_tonnes
         else e.est_emissions_tonnes end                                                          as gridwatch_method_t,
    x.est_emissions_tonnes                                                                        as ghgrp_t,
    case when b.year_local >= tb.lo
         then b.gas_mw * t.g_co2e_per_kwh / 1000.0 end                                            as taf_t,

    (b.gas_mw * i.gas_d + b.nuclear_mw * i.nuc_d + b.hydro_mw * i.hyd_d + b.wind_mw * i.win_d
     + b.solar_mw * i.sol_d + b.biofuel_mw * i.bio_d + coalesce(b.other_mw, 0) * i.oth_d) / 1000.0 as ipcc_direct_t,
    (b.gas_mw * i.gas_l + b.nuclear_mw * i.nuc_l + b.hydro_mw * i.hyd_l + b.wind_mw * i.win_l
     + b.solar_mw * i.sol_l + b.biofuel_mw * i.bio_l + coalesce(b.other_mw, 0) * i.oth_l) / 1000.0 as ipcc_lifecycle_t
from base b
cross join ipcc i
cross join taf_bounds tb
left join taf t on t.year = least(b.year_local, tb.hi)
left join {{ ref('stg_gridwatch') }} gw on date_trunc('hour', gw.ts) = b.hour
left join {{ ref('int_gas_emissions_est') }} e on e.ts = b.hour
left join {{ ref('int_gas_emissions_ghgrp') }} x on x.ts = b.hour
