# Emission Factors & Methods

Nobody measures Ontario's grid carbon intensity directly. Every figure, including Gridwatch's, is an **estimate**:
a list of how much each plant generated in an hour, multiplied by how much CO₂e each kind of generation emits per kWh.
The estimates differ mainly in *which emission factors they use*, and each has strengths and weaknesses.
This page publishes six side by side, with their assumptions and sources, so you can choose the one that fits your purpose.

```sql annual
SELECT * FROM ontario_grid.emission_methods_annual WHERE year BETWEEN 2020 AND 2025
```

```sql monthly
SELECT * FROM ontario_grid.emission_methods_monthly
```

```sql monthly_chart
-- month as a label: this Evidence version does not draw multi-series lines on a date axis
-- when the series start at different dates, so use a category axis kept in time order.
SELECT strftime(month, '%Y-%m') AS month_label, method, intensity_g_per_kwh
FROM ontario_grid.emission_methods_monthly
ORDER BY month, method
```

```sql factors
SELECT * FROM ontario_grid.emission_factors_published
```

```sql plants
SELECT * FROM ontario_grid.plant_factors_compare
```

```sql ipcc
SELECT entity AS fuel, scope, g_co2e_per_kwh
FROM ontario_grid.emission_factors_published
WHERE method LIKE 'ipcc%'
ORDER BY entity, scope
```

## How they compare

<BarChart
    data={annual}
    x=year_label
    y=intensity_g_per_kwh
    series=method
    type=grouped
    sort=false
    title='Average grid intensity by method (g CO₂e/kWh)'
    yAxisTitle='g CO₂e/kWh'
    chartAreaHeight=340
/>

<DataTable data={annual} rows=12 search=true>
    <Column id=year fmt='0' />
    <Column id=method />
    <Column id=emissions_mt title='Emissions (Mt)' fmt='0.00' />
    <Column id=intensity_g_per_kwh title='g/kWh' fmt='0.0' />
    <Column id=hours_covered_pct title='Hours covered (%)' fmt='0.0' />
</DataTable>

Intensity is emissions divided by all generation on the hours a method covers, so methods with gaps stay comparable.
2019 (from May) and 2026 are partial years and are left out of the chart; they are in the monthly series below.

<LineChart
    data={monthly_chart}
    x=month_label
    y=intensity_g_per_kwh
    series=method
    sort=false
    xAxisTitle='Months, May 2019 to present (left to right)'
    title='Monthly grid intensity by method (g CO₂e/kWh)'
    yAxisTitle='g CO₂e/kWh'
    chartAreaHeight=340
/>

<DownloadData data={annual} queryID=annual text="Download annual comparison (CSV)" />
&nbsp;
<DownloadData data={monthly} queryID=monthly text="Download monthly comparison (CSV)" />

**Why the numbers differ.** Methods 1, 2 and 4 count only gas; 3 measures gas plant by plant; 5 and 6 give every fuel a
factor. Lifecycle (6) adds the emissions of building and fuelling plants, so it is always higher than direct (5).
Gridwatch (1, 2) leaves out some newer gas plants, so it sits below the measured series (3).

## The six methods

### 1. Gridwatch (reported)

**What it is.** The hourly CO₂e figure published by [Gridwatch](https://live.gridwatch.ca/help-and-about.html), taken as reported.

**Assumptions.** Gridwatch states that its factors come from a 2011 peer-reviewed study by Niagara College
(*Hourly Emission Factors for the Consumption of Purchased Electricity within a Specific Power Market*, K. Frommann),
that each generating facility has its own factor, and that only coal, natural gas and oil are counted as emitting
(nuclear, hydro, wind, solar and biomass count as zero). It does not publish the numbers.

**Strengths.** The most widely used Ontario figure; it matches the Gridwatch site; it is a per-plant, hourly method.

**Weaknesses.** Our copy of its history starts in October 2021 and has gaps (see *hours covered* above). The factors predate
plants built after 2011: Gridwatch's total does not respond to **Napanee** (about 500 MW on average), East Windsor G3 or the
Hydrogen Ready plant, even though its own plant feed shows them running. If Napanee emits like other combined-cycle plants,
Gridwatch understates gas emissions by roughly 13–16% in 2022–2024. Direct emissions only.

### 2. Gridwatch method, gaps filled

**What it is.** Method 1 where Gridwatch has a reading; otherwise an estimate built the way Gridwatch builds it.

**Assumptions.** Per-plant factors are *fitted* so that IESO's hourly gas-plant output reproduces Gridwatch's published
emissions (non-negative least squares over 38,000 hours). They are then applied to IESO output for the missing hours, and back to May 2019.

**Strengths.** Fills every gap and extends the series consistently with Gridwatch. The fit is tight: R² 0.9999, 0.16% average
error on held-out 50-day blocks, intensity within about 0.3 g/kWh of Gridwatch where both exist.

**Weaknesses.** Inherits Gridwatch's omissions (it reproduces Napanee's missing emissions). The factors are fitted, not published.

### 3. Measured per plant (ECCC GHGRP)

**What it is.** Each gas plant's *reported* annual emissions divided by its annual output from IESO, giving a measured factor per plant and year,
applied to that plant's hourly output.

**Assumptions.** Source: Environment and Climate Change Canada's
[Greenhouse Gas Reporting Program](https://open.canada.ca/data/en/dataset/a8ba14b7-7f23-462a-bdbb-83b0ef629823)
(reported direct emissions per facility, 2004–2024; searchable in the [facility tool](https://climate-change.canada.ca/facility-emissions/)),
and IESO's [generator output reports](https://www.ieso.ca/en/Power-Data/Data-Directory). All units of a facility share its factor. Factors cover
2020–2024; later years reuse the latest. Plants without a factor (small or unmatched, about 2% of tonnes) use that year's fleet average.

**Strengths.** Based on reported emissions, includes every plant that reports (including Napanee), and can be audited against the public data.
Combined-cycle plants are very stable year to year (about 2–4%), which supports applying a yearly factor to hourly output.

**Weaknesses.** Annual resolution: within a year it assumes emissions track output. For **cogeneration** plants the reported tonnes include steam sold to a host,
which overstates their electricity-only intensity; peakers and dual-fuel plants (e.g. Lennox) vary a lot year to year. GHGRP data lags by more than a year.

### 4. TAF single gas factor

**What it is.** One provincial intensity for natural-gas generation per year, multiplied by hourly gas output.

**Assumptions.** The Toronto Atmospheric Fund's
[Ontario Electricity Emissions Factors and Guidelines](https://taf.ca/publications/ontario-electricity-emissions-factors-and-guidelines/)
publishes gas-fired intensity from Canada's National Inventory Report ([dataset](https://open.canada.ca/data/en/dataset/779c7bcf-4982-47eb-af1b-a33618a05e5b))
(e.g. 446 g/kWh for 2024). It **includes transmission and distribution losses**, so it is 5–8% above a per-kWh-generated figure. 2025–2026 are TAF estimates.

**Strengths.** Simple, citable and annually updated; available back to 2015.

**Weaknesses.** Treats a combined-cycle plant and a peaker the same; the loss gross-up makes it high when compared with generation-based methods.

### 5 & 6. IPCC 2014 generic factors, direct and lifecycle

**What it is.** A fixed factor for every fuel (g CO₂e/kWh) applied to IESO's hourly fuel mix.

**Assumptions.** The values are the defaults published by [Electricity Maps](https://github.com/electricitymaps/electricitymaps-contrib/blob/master/config/defaults.yaml),
labelled IPCC 2014 (BEIS 2021 for biomass direct). They are global, not Ontario-specific. *Direct* counts combustion only; *lifecycle* adds
construction, fuel supply and decommissioning. Fuel mix is used from May 2019: before that, IESO's plant-to-fuel mapping misclassifies retired plants.

<DataTable data={ipcc}>
    <Column id=fuel />
    <Column id=scope />
    <Column id=g_co2e_per_kwh title='g CO₂e/kWh' fmt='0' />
</DataTable>

**Strengths.** The only methods that give every source a factor, so they work for any grid mix and allow lifecycle comparisons.

**Weaknesses.** Generic: the gas factor does not reflect Ontario's plants (direct gas 370 vs about 410 measured). Lifecycle is not comparable with
direct figures such as Gridwatch's or GHGRP's.

## Emission factor for each plant

How the two plant-level methods rate each gas plant (most recent year available), largest plants first.
Where they disagree strongly (Napanee: Gridwatch's method gives about 0), that is the omission described above.

<DataTable data={plants} rows=15 search=true>
    <Column id=generator title='Plant (IESO unit)' />
    <Column id=pct_of_gas_output title='% of gas' fmt='0.0' />
    <Column id=gridwatch_method_g_per_kwh title='Gridwatch fit g/kWh' fmt='0' />
    <Column id=ghgrp_measured_g_per_kwh title='GHGRP g/kWh' fmt='0' />
    <Column id=ghgrp_year title='Year' fmt='0' />
</DataTable>

## Download the factors

Every factor used by any method, by plant, fuel and year, with its source link and notes (g CO₂e/kWh).
Multiply by 1 to read kg per MWh, or divide by 1000 for tonnes per MWh.

<DownloadData data={factors} queryID=factors text="Download all emission factors (CSV)" />

<DataTable data={factors} rows=10 search=true>
    <Column id=method />
    <Column id=entity />
    <Column id=year fmt='0' />
    <Column id=g_co2e_per_kwh title='g/kWh' fmt='0.0' />
    <Column id=source />
</DataTable>

## Limitations

- The fuel mix before May 2019 is unreliable (retired coal and unmapped plants land in "other"), so the comparison starts then.
- GHGRP factors are annual and, for cogeneration plants, include steam; other plants are matched to IESO units by name, and a few small facilities are unmatched.
- Gridwatch's own factors are not published. Method 2 reproduces them statistically; it is not a copy.
- None of these methods includes upstream (gas production and pipeline) emissions except the IPCC lifecycle factors.
