-- Fitted factors must be physical: non-negative and below ~0.8 t/MWh (open-cycle peakers).
select generator, t_co2e_per_mwh
from {{ ref('gas_emission_factors') }}
where t_co2e_per_mwh < 0 or t_co2e_per_mwh > 0.8
