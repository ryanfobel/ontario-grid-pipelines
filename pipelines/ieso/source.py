"""dlt source for IESO hourly generation data by fuel type.

Three data paths, unified into a single incremental resource:

  2010–2018      GOC annual Excel files (.ashx) — plant-level output,
                 aggregated to fuel types using plant→fuel mapping from
                 the IESO daily XML report (available ~3 months back).

  2019-01–04     GOC-2019-Jan-April.ashx — same Excel format.

  2019-05+       Monthly generator output reports (reports.ieso.ca):
                 plant-level rows with a Fuel Type column, summed by fuel (no plant
                 mapping needed). IESO times are hour-ending EST.

Run with --ieso-start 2010-01-01 to backfill the entire history from 2010.
Incremental runs fetch only new months.
"""
from __future__ import annotations

import functools
import io
import xml.etree.ElementTree as ET
import datetime as dt
from datetime import date, timedelta
from typing import Iterator

import dlt
import pandas as pd
import requests

from pipelines.retry_utils import retry_http_request
from pipelines.timeutil import to_utc_iso

# Monthly plant-level report (2019-05+): one row per generator/day/measurement with
# 24 hourly columns and a Fuel Type column, so fuel totals need no plant mapping.
GEN_OUTPUT_URL = (
    "http://reports.ieso.ca/public/GenOutputCapabilityMonth/"
    "PUB_GenOutputCapabilityMonth_{year}{month:02d}.csv"
)
GOC_EXCEL_URL = (
    "https://ieso.ca/-/media/Files/IESO/Power-Data/data-directory/GOC-{year}.ashx"
)
GOC_2019_JAN_APR_URL = (
    "https://ieso.ca/-/media/Files/IESO/Power-Data/data-directory/GOC-2019-Jan-April.ashx"
)
XML_DAILY_URL = (
    "http://reports.ieso.ca/public/GenOutputCapability/PUB_GenOutputCapability_{date}.xml"
)
XML_NS = "{http://www.theIMO.com/schema}"

FUEL_COLS = ["nuclear", "gas", "hydro", "wind", "solar", "biofuel", "other", "total"]
_REPORT_FUELS = {"NUCLEAR": "nuclear", "GAS": "gas", "HYDRO": "hydro",
                 "WIND": "wind", "SOLAR": "solar", "BIOFUEL": "biofuel"}


@dlt.source(name="ieso")
def ieso_source(start: str | None = None) -> dlt.SourceReference:
    """IESO hourly generation by fuel.

    ``start`` (ISO date) backfills from that date regardless of incremental state.
    Setting an end bound makes dlt treat it as a range backfill, so the cursor state
    is not used or advanced and months before the stored cursor are not filtered out.
    """
    if start:
        return ieso_generation(
            updated_at=dlt.sources.incremental(
                "timestamp",
                initial_value=f"{start[:10]}T00:00:00",
                end_value="2100-01-01T00:00:00+00:00",
            )
        )
    return ieso_generation()


# Declared explicitly so every column exists even when a source never populates it
# (the monthly report only yields "other" for unknown fuel types; stg_ieso_generation
# reads it unconditionally).
_COLUMNS = {
    "timestamp": {"data_type": "timestamp", "nullable": False},
    **{f: {"data_type": "double"} for f in FUEL_COLS},
}


@dlt.resource(
    name="ieso_generation",
    write_disposition="merge",
    primary_key="timestamp",
    columns=_COLUMNS,
)
def ieso_generation(
    updated_at: dlt.sources.incremental[str] = dlt.sources.incremental(
        "timestamp",
        # Default start: 2019-05 (monthly reports available, no large Excel downloads).
        # To backfill 2010-2018 run migrate_historical.py or set initial_value to
        # "2010-01-01T00:00:00" and trigger a --full-refresh.
        initial_value="2019-05-01T00:00:00",
    ),
) -> Iterator[dict]:
    start = date.fromisoformat(updated_at.start_value[:10])
    end = date.today()

    # ── Pre-2019: GOC Excel files ──────────────────────────────────────────
    mapping = _get_plant_fuel_mapping() if start < date(2019, 5, 1) else {}
    if start < date(2019, 5, 1) and not mapping:
        # Name inference alone mis-assigns many gas plants to "other"; skip instead.
        print("IESO: plant→fuel mapping unavailable — skipping pre-2019 Excel history")
    elif start < date(2019, 5, 1):
        for year in range(max(2010, start.year), 2019):
            print(f"IESO: fetching GOC Excel {year}")
            yield from _yield_from_excel(
                GOC_EXCEL_URL.format(year=year), mapping, start, end, year=year
            )

        # Jan–Apr 2019 special file
        if end >= date(2019, 1, 1):
            print("IESO: fetching GOC-2019-Jan-April Excel")
            yield from _yield_from_excel(
                GOC_2019_JAN_APR_URL, mapping,
                max(start, date(2019, 1, 1)), min(end, date(2019, 4, 30)),
            )

    # ── 2019-05+: monthly generator output report ──────────────────────────
    csv_start = date(max(start.year, 2019), 5 if start < date(2019, 5, 1) else start.month, 1)
    if start >= date(2019, 5, 1):
        csv_start = date(start.year, start.month, 1)
    else:
        csv_start = date(2019, 5, 1)

    cursor = csv_start
    while cursor <= end:
        yield from _yield_from_monthly_report(cursor.year, cursor.month)
        cursor = _next_month(cursor)


# ── Plant→fuel mapping ────────────────────────────────────────────────────

@retry_http_request
def _fetch_xml(url: str, timeout: int = 30) -> requests.Response:
    """Fetch XML with retry logic."""
    response = requests.get(url, timeout=timeout)
    response.raise_for_status()
    return response


def _get_plant_fuel_mapping() -> dict[str, str]:
    """Fetch generator→fuel-type mapping from the most recent available IESO daily XML."""
    for days_back in range(1, 10):
        target = (date.today() - timedelta(days=days_back)).strftime("%Y%m%d")
        url = XML_DAILY_URL.format(date=target)
        try:
            r = _fetch_xml(url)
            m = _parse_xml_mapping(r.text)
            print(f"IESO: loaded plant→fuel mapping for {len(m)} generators from {target}")
            return m
        except requests.RequestException:
            continue
    print("IESO: could not fetch XML mapping; falling back to name inference")
    return {}


def _parse_xml_mapping(xml_text: str) -> dict[str, str]:
    root = ET.fromstring(xml_text)
    generators = (
        root.find(f"{XML_NS}IMODocBody")
        .find(f"{XML_NS}Generators")
        .findall(f"{XML_NS}Generator")
    )
    return {
        _norm(gen.find(f"{XML_NS}GeneratorName").text): gen.find(f"{XML_NS}FuelType").text.lower()
        for gen in generators
    }


def _infer_fuel_from_name(name: str) -> str:
    """Best-effort fuel classification by generator name for generators not in XML."""
    n = name.lower()
    if any(k in n for k in ("nuclear", "pickering", "darlington", "bruce")):
        return "nuclear"
    if "wind" in n:
        return "wind"
    if any(k in n for k in ("solar", " pv")):
        return "solar"
    if any(k in n for k in ("biofuel", "biomass", "bio fuel")):
        return "biofuel"
    if any(k in n for k in ("beck", "niagara falls", "hydro", "lac ", "chenaux",
                             "madawaska", "des joachims", "saunders", "arnprior",
                             "queenston", "ottawa river")):
        return "hydro"
    if any(k in n for k in ("gas", "cogen", "ccgt", "lennox", " gu ")):
        return "gas"
    return "other"


def _norm(name: str) -> str:
    return name.strip().upper()


# ── Excel path (2010–2019-04) ─────────────────────────────────────────────

@retry_http_request
def _fetch_excel(url: str, timeout: int = 180) -> requests.Response:
    """Fetch Excel file with retry logic."""
    response = requests.get(url, timeout=timeout)
    response.raise_for_status()
    return response


def _yield_from_excel(
    url: str,
    mapping: dict[str, str],
    start: date,
    end: date,
    year: int | None = None,
) -> Iterator[dict]:
    try:
        r = _fetch_excel(url)
    except requests.RequestException as exc:
        print(f"IESO: skipping {url}: {exc}")
        return

    df = pd.read_excel(io.BytesIO(r.content), engine="openpyxl")

    # Year-specific quirks documented in the original core.py
    if year is not None:
        drop_cols = {2010: "Unnamed: 2", 2011: "Unnamed: 2", 2012: "a"}
        if year in drop_cols:
            df = df.drop(columns=[drop_cols[year]], errors="ignore")

    df = df.rename(columns={"Hour": "HOUR", "Date": "DATE"})
    df = df[pd.notna(df["DATE"])].copy()
    df["HOUR"] = df["HOUR"].astype(int) - 1  # 1-based → 0-based

    gen_cols = [c for c in df.columns if c not in {"DATE", "HOUR", "TOTAL"}]

    for _, row in df.iterrows():
        try:
            row_date = row["DATE"].date()
        except AttributeError:
            row_date = pd.Timestamp(row["DATE"]).date()

        if row_date < start or row_date > end:
            continue

        timestamp = to_utc_iso(
            dt.datetime.combine(row_date, dt.time(int(row["HOUR"]))), "est_fixed"
        )
        fuel_totals: dict[str, float] = {f: 0.0 for f in FUEL_COLS if f != "total"}

        for gen in gen_cols:
            val = row.get(gen)
            if pd.isna(val):
                continue
            fuel = mapping.get(_norm(str(gen))) or _infer_fuel_from_name(str(gen))
            fuel_totals[fuel if fuel in fuel_totals else "other"] += float(val)

        # Prefer the Excel's own TOTAL if present (catches any generators we missed)
        excel_total = row.get("TOTAL")
        total = float(excel_total) if pd.notna(excel_total) else sum(fuel_totals.values())

        yield {"timestamp": timestamp, **fuel_totals, "total": total}


# ── CSV path (2019-05+) ───────────────────────────────────────────────────

@retry_http_request
def _fetch_csv(url: str, timeout: int = 30) -> requests.Response:
    """Fetch CSV with retry logic."""
    response = requests.get(url, timeout=timeout)
    response.raise_for_status()
    return response


@functools.lru_cache(maxsize=2)
def read_monthly_report(year: int, month: int) -> pd.DataFrame | None:
    """One month's generator ``Output`` rows with numeric ``Hour 1..24`` columns and a
    normalised ``fuel`` column, or None (reported loudly) if it cannot be read.

    Cached so the fuel-total resource and the gas-plant loader share one fetch.
    """
    url = GEN_OUTPUT_URL.format(year=year, month=month)
    try:
        r = _fetch_csv(url)
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else "?"
        print(f"IESO: {year}-{month:02d} generator report unavailable (HTTP {status}): {url}")
        return None
    except requests.RequestException as exc:
        print(f"IESO: {year}-{month:02d} generator report request failed: {exc}")
        return None

    lines = r.text.splitlines()
    # A few "\\Report name" preamble lines precede the header.
    start = next((i for i, ln in enumerate(lines) if ln.startswith("Delivery Date")), None)
    if start is None:
        print(f"IESO: {year}-{month:02d} report has no header row (got {lines[:1]!r}): {url}")
        return None
    df = pd.read_csv(io.StringIO("\n".join(lines[start:])), index_col=False, low_memory=False)
    out = df[df["Measurement"] == "Output"].copy()
    hour_cols = [c for c in out.columns if c.startswith("Hour ")]
    # Some cells are blank or non-numeric; those generators simply did not report.
    out[hour_cols] = out[hour_cols].apply(pd.to_numeric, errors="coerce")
    out["fuel"] = out["Fuel Type"].str.upper().map(_REPORT_FUELS).fillna("other")
    return out


def _yield_from_monthly_report(year: int, month: int) -> Iterator[dict]:
    """Hourly fuel totals for one month from IESO's generator output report.

    Sums the ``Output`` rows by fuel type. IESO times are hour-ending EST, so
    ``Hour N`` starts at ``N-1`` EST. Hours no generator reported (e.g. the future
    part of the current month) are skipped rather than emitted as zeros.
    """
    out = read_monthly_report(year, month)
    if out is None:
        return
    hour_cols = [c for c in out.columns if c.startswith("Hour ")]
    totals = out.groupby(["Delivery Date", "fuel"])[hour_cols].sum(min_count=1)
    reported = out.groupby("Delivery Date")[hour_cols].count().gt(0)
    for day in sorted(out["Delivery Date"].unique()):
        for col in hour_cols:
            if not reported.loc[day, col]:
                continue
            hour = int(col.split()[1])
            fuels = {f: 0.0 for f in FUEL_COLS if f != "total"}
            for fuel in fuels:
                if (day, fuel) in totals.index and pd.notna(totals.loc[(day, fuel), col]):
                    fuels[fuel] = float(totals.loc[(day, fuel), col])
            naive = dt.datetime.fromisoformat(str(day)) + dt.timedelta(hours=hour - 1)
            yield {
                "timestamp": to_utc_iso(naive, "est_fixed"),
                **fuels,
                "total": sum(fuels.values()),
            }


def _next_month(d: date) -> date:
    return date(d.year + 1, 1, 1) if d.month == 12 else date(d.year, d.month + 1, 1)
