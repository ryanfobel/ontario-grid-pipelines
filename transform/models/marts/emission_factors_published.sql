{{ config(materialized='table') }}

-- Every emission factor used by any method, in one long table (g CO2e/kWh), with its source.
-- This is the table offered for download on the dashboard's "Emission factors & methods" page.
select 'gridwatch_method'            as method,
       'direct'                      as scope,
       'plant'                       as entity_type,
       generator                     as entity,
       null::integer                 as year,
       t_co2e_per_mwh * 1000.0       as g_co2e_per_kwh,
       'Fitted to Gridwatch published emissions (non-negative least squares on IESO plant output)' as source,
       'https://live.gridwatch.ca/help-and-about.html'  as source_url,
       case when gridwatch_ignores_plant
            then 'Gridwatch emissions do not respond to this plant (not in its factor table); factor ~0 by construction'
            else 'Constant over time: Gridwatch uses one factor per plant' end as notes
from {{ ref('gas_emission_factors') }}

union all
select 'ghgrp_measured', 'direct', 'plant', generator, year,
       t_co2e_per_mwh * 1000.0,
       'ECCC Greenhouse Gas Reporting Program: reported annual tonnes CO2e / IESO annual MWh',
       'https://open.canada.ca/data/en/dataset/a8ba14b7-7f23-462a-bdbb-83b0ef629823',
       ghgrp_facility_name || ' (GHGRP ' || ghgrp_id || '); shared by all units of the facility; cogeneration includes steam'
from {{ ref('emission_factors_ghgrp') }}

union all
select 'taf_single_factor', 'direct', 'fleet', 'Ontario gas-fired generation (all plants)', year,
       g_co2e_per_kwh::double,
       'Toronto Atmospheric Fund, Ontario Electricity Emissions Factors and Guidelines (NIR-based)',
       source_url,
       'Includes transmission and distribution losses; ' || basis || coalesce('. ' || nullif(notes, ''), '')
from {{ ref('emission_factors_taf_gas') }}

union all
select 'ipcc_2014_' || scope, scope, 'fuel', fuel, null::integer,
       g_co2e_per_kwh::double,
       source_label || ' (as published by Electricity Maps)',
       source_url,
       coalesce(nullif(notes, ''), 'Generic global value, not Ontario-specific')
from {{ ref('emission_factors_ipcc2014') }}
