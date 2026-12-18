{{ config(materialized='view') }}

-- Hourly output (MW) of each gas plant, loaded directly by pipelines/ieso/gas_output.py.
-- Blank cells in IESO's report (plant did not report) are absent rows, treated as 0 downstream.
{% if source_exists('ieso_gas_output') %}
select
    timestamp::timestamptz as ts,
    generator,
    output_mw::double      as output_mw
from raw.ieso_gas_output
{% else %}
select null::timestamptz as ts, null::varchar as generator, null::double as output_mw
where false
{% endif %}
