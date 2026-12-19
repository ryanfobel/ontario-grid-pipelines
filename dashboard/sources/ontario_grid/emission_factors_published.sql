-- Every factor used by any method (g CO2e/kWh) with its source: the downloadable table.
SELECT method, scope, entity_type, entity, year, ROUND(g_co2e_per_kwh, 1) AS g_co2e_per_kwh,
       source, source_url, notes
FROM main_marts.emission_factors_published
ORDER BY method, entity_type, entity, year
