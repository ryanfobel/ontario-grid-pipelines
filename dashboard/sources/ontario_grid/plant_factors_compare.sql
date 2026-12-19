-- Per gas plant: the factor each plant-level method uses (g CO2e/kWh) and its share of recent output.
WITH recent AS (
    SELECT generator, SUM(output_mw) AS mwh
    FROM main_staging.stg_ieso_gas_output
    WHERE ts >= (SELECT MAX(ts) FROM main_staging.stg_ieso_gas_output) - INTERVAL 365 DAY
    GROUP BY generator
),
fit AS (
    SELECT entity AS generator, g_co2e_per_kwh AS gridwatch_fit
    FROM main_marts.emission_factors_published WHERE method = 'gridwatch_method'
),
measured AS (
    SELECT entity AS generator, g_co2e_per_kwh AS ghgrp_measured, year AS ghgrp_year
    FROM main_marts.emission_factors_published
    WHERE method = 'ghgrp_measured'
    QUALIFY ROW_NUMBER() OVER (PARTITION BY entity ORDER BY year DESC) = 1
)
SELECT r.generator,
       ROUND(100.0 * r.mwh / SUM(r.mwh) OVER (), 1) AS pct_of_gas_output,
       ROUND(f.gridwatch_fit, 0)   AS gridwatch_method_g_per_kwh,
       ROUND(m.ghgrp_measured, 0)  AS ghgrp_measured_g_per_kwh,
       m.ghgrp_year                AS ghgrp_year
FROM recent r
LEFT JOIN fit f USING (generator)
LEFT JOIN measured m USING (generator)
WHERE r.mwh > 0
ORDER BY pct_of_gas_output DESC
