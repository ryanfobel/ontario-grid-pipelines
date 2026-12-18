{{ config(severity='warn') }}

-- Drift monitor: over the last year, hours with both a Gridwatch reading and an estimate must agree
-- to within 3% on average. A failure usually means the factors need refitting
-- (scripts/fit_emission_factors.py), e.g. after Gridwatch changes its method.
with both_ as (
    select abs(e.est_emissions_tonnes - gw.total_emissions_tonnes) as abs_err,
           gw.total_emissions_tonnes                               as truth
    from {{ ref('int_gas_emissions_est') }} e
    join {{ ref('stg_gridwatch') }} gw on gw.ts = e.ts
    where gw.power_generated_mw > 0 and gw.total_emissions_tonnes > 0
      and e.ts >= (select max(ts) from {{ ref('int_gas_emissions_est') }}) - interval 365 day
)
select sum(abs_err) / nullif(sum(truth), 0) as mean_abs_pct_error, count(*) as hours
from both_
having count(*) >= 100 and sum(abs_err) / nullif(sum(truth), 0) > 0.03
