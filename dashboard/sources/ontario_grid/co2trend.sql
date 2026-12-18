-- Gridwatch's reading where it has one; otherwise the estimate from IESO gas-plant output.
SELECT
    hour,
    co2e_intensity_final_gco2_per_kwh AS co2,
    CASE co2e_source WHEN 'gridwatch' THEN 'Gridwatch' ELSE 'Estimated' END AS source
FROM main_marts.fct_co2_intensity
WHERE hour >= (SELECT MAX(hour) FROM main_marts.fct_co2_intensity
               WHERE co2e_intensity_final_gco2_per_kwh IS NOT NULL) - INTERVAL 30 DAY
  AND co2e_intensity_final_gco2_per_kwh IS NOT NULL
ORDER BY hour
