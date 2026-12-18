{{ config(severity='warn') }}

-- A gas plant that produced output in the last 60 days has no row in gas_emission_factors, so
-- its emissions are being estimated as zero. Refit with scripts/fit_emission_factors.py.
select o.generator, sum(o.output_mw) as mwh_last_60_days
from {{ ref('stg_ieso_gas_output') }} o
left join {{ ref('gas_emission_factors') }} f using (generator)
where f.generator is null
  and o.ts >= (select max(ts) from {{ ref('stg_ieso_gas_output') }}) - interval 60 day
group by o.generator
having sum(o.output_mw) > 0
