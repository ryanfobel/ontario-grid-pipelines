-- Monthly (Eastern calendar) CO2e statistics. Hours without a Gridwatch reading use the estimate
-- from IESO gas-plant output, which also extends the series back to 2019-05.
SELECT
    CAST(DATE_TRUNC('month', hour AT TIME ZONE 'America/Toronto') AS DATE) AS month,
    ROUND(AVG(co2e_intensity_final_gco2_per_kwh), 1) AS avg_co2_intensity,
    ROUND(MIN(co2e_intensity_final_gco2_per_kwh), 1) AS min_co2_intensity,
    ROUND(MAX(co2e_intensity_final_gco2_per_kwh), 1) AS max_co2_intensity,
    ROUND(100.0 * COUNT(*) FILTER (WHERE co2e_source = 'estimated') / COUNT(*), 1) AS pct_hours_estimated
FROM main_marts.fct_co2_intensity
WHERE co2e_intensity_final_gco2_per_kwh IS NOT NULL
GROUP BY 1
ORDER BY 1
