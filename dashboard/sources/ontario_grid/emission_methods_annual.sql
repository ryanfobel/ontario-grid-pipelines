-- Annual emissions and intensity by estimation method (Eastern calendar year).
-- Intensity = emissions / generation over the hours where the method has data, so methods with gaps
-- (Gridwatch) stay comparable; hours_covered_pct says how much of the year each method covers.
WITH long AS (
    UNPIVOT (
        SELECT hour, year_local, total_mw, gridwatch_t, gridwatch_method_t, ghgrp_t, taf_t,
               ipcc_direct_t, ipcc_lifecycle_t
        FROM main_marts.fct_emissions_methods
    )
    ON gridwatch_t, gridwatch_method_t, ghgrp_t, taf_t, ipcc_direct_t, ipcc_lifecycle_t
    INTO NAME method VALUE emissions_t
),
totals AS (SELECT year_local, COUNT(*) AS n_hours FROM main_marts.fct_emissions_methods GROUP BY 1)
SELECT
    l.year_local AS year,
    CAST(l.year_local AS VARCHAR) AS year_label,
    CASE l.method
        WHEN 'gridwatch_t'        THEN '1 Gridwatch (reported)'
        WHEN 'gridwatch_method_t' THEN '2 Gridwatch method, gaps filled'
        WHEN 'ghgrp_t'            THEN '3 Measured per plant (GHGRP)'
        WHEN 'taf_t'              THEN '4 TAF single gas factor'
        WHEN 'ipcc_direct_t'      THEN '5 IPCC 2014 direct'
        WHEN 'ipcc_lifecycle_t'   THEN '6 IPCC 2014 lifecycle'
    END AS method,
    ROUND(SUM(l.emissions_t) / 1e6, 2) AS emissions_mt,
    ROUND(1000 * SUM(l.emissions_t) / SUM(l.total_mw), 1) AS intensity_g_per_kwh,
    ROUND(100.0 * COUNT(*) / ANY_VALUE(t.n_hours), 1) AS hours_covered_pct
FROM long l
JOIN totals t USING (year_local)
WHERE l.emissions_t IS NOT NULL
GROUP BY l.year_local, l.method
ORDER BY year, method
