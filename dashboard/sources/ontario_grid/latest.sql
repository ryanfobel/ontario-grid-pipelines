-- Latest hour with both IESO generation and a CO2e value (Gridwatch reading, else the estimate).
-- Gridwatch can report an hour before IESO publishes it, so the newest row alone may be half empty.
SELECT
    hour,
    total_mw,
    clean_pct,
    co2e_intensity_final_gco2_per_kwh AS co2e_intensity_gco2_per_kwh,
    co2e_source
FROM main_marts.fct_co2_intensity
WHERE clean_pct IS NOT NULL
  AND co2e_intensity_final_gco2_per_kwh IS NOT NULL
ORDER BY hour DESC
LIMIT 1
