-- Monthly intensity (g CO2e/kWh, Eastern calendar month) by method, on the hours each method covers.
WITH long AS (
    UNPIVOT (
        SELECT hour, total_mw, gridwatch_t, gridwatch_method_t, ghgrp_t, taf_t, ipcc_direct_t, ipcc_lifecycle_t
        FROM main_marts.fct_emissions_methods
    )
    ON gridwatch_t, gridwatch_method_t, ghgrp_t, taf_t, ipcc_direct_t, ipcc_lifecycle_t
    INTO NAME method VALUE emissions_t
)
SELECT
    CAST(DATE_TRUNC('month', hour AT TIME ZONE 'America/Toronto') AS DATE) AS month,
    CASE method
        WHEN 'gridwatch_t'        THEN '1 Gridwatch (reported)'
        WHEN 'gridwatch_method_t' THEN '2 Gridwatch method, gaps filled'
        WHEN 'ghgrp_t'            THEN '3 Measured per plant (GHGRP)'
        WHEN 'taf_t'              THEN '4 TAF single gas factor'
        WHEN 'ipcc_direct_t'      THEN '5 IPCC 2014 direct'
        WHEN 'ipcc_lifecycle_t'   THEN '6 IPCC 2014 lifecycle'
    END AS method,
    ROUND(1000 * SUM(emissions_t) / SUM(total_mw), 1) AS intensity_g_per_kwh
FROM long
WHERE emissions_t IS NOT NULL
GROUP BY 1, 2
ORDER BY 1, 2
