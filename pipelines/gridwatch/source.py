"""dlt source for gridwatch.ca — live Ontario grid data.

Ported from src/ontario_grid_data/gridwatch.py in ontario-grid-data.
Original uses Firefox; this version uses Chrome for CI compatibility.
Scrapes https://live.gridwatch.ca/home-page.html once per run and yields
the current hourly reading. dlt's merge + primary_key deduplicates.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Iterator

import dlt
from pipelines.timeutil import to_utc_iso
from selenium import webdriver
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By

import logging

from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

logger = logging.getLogger(__name__)


class IncompleteReadingError(RuntimeError):
    """The page was scraped before its summary totals finished loading."""


GRIDWATCH_URL = "https://live.gridwatch.ca/home-page.html"

SOURCES = ["nuclear", "hydro", "gas", "wind", "biofuel", "solar"]

# Keys scraped via the "//p[contains(...)]" XPath pattern
_SUMMARY_TEXT_FIELDS = {
    "POWER GENERATED": ("power_generated_mw", "MW"),
    "ONTARIO DEMAND": ("ontario_demand_mw", "MW"),
    "TOTAL EMISSIONS": ("total_emissions_tonnes", "tonnes"),
    "CO2e INTENSITY": ("co2e_intensity_gco2_per_kwh", "g/kWh"),
}


@dlt.source(name="gridwatch")
def gridwatch_source() -> dlt.SourceReference:
    return gridwatch_readings()


@dlt.resource(
    name="gridwatch_readings",
    write_disposition="merge",
    primary_key="timestamp",
)
def gridwatch_readings() -> Iterator[dict]:
    driver = _make_driver()
    try:
        yield _scrape(driver)
    finally:
        driver.quit()


def _make_driver() -> webdriver.Chrome:
    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    return webdriver.Chrome(options=opts)


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=2, min=2, max=30),
    retry=retry_if_exception_type(
        (TimeoutException, WebDriverException, IncompleteReadingError)
    ),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)
def _scrape(driver: webdriver.Chrome) -> dict:
    driver.get(GRIDWATCH_URL)

    time_of_reading = "updating data..."
    while time_of_reading == "updating data...":
        time_of_reading = driver.find_element(
            By.XPATH, '//span[@bind="timeOfReading"]/parent::div'
        ).text

    record: dict = {"timestamp": _parse_timestamp(time_of_reading)}

    # Imports / exports (span[@bind=...])
    for key in ["imports", "exports", "netImportExports"]:
        field = re.sub(r"(?<!^)(?=[A-Z])", "_", key).lower() + "_mw"
        val = driver.find_element(By.XPATH, f'//span[@bind="{key}"]/parent::div').text
        record[field] = _parse_float(val.replace(" MW", "").replace(",", ""))

    # Summary totals (p[contains(text(),...)])
    for label, (field, unit) in _SUMMARY_TEXT_FIELDS.items():
        val = driver.find_element(
            By.XPATH,
            f"//p[contains(text(), '{label}')]/parent::div/following-sibling::div",
        ).text
        cleaned = val.replace(f" {unit}", "").replace(",", "").strip()
        record[field] = _parse_float(cleaned)

    # Per-source output (MW) and percentage
    for source in SOURCES:
        pct_val = driver.find_element(
            By.XPATH, f'//span[@bind="{source}Percentage"]/parent::div'
        ).text
        out_val = driver.find_element(
            By.XPATH, f'//span[@bind="{source}Output"]/parent::div'
        ).text
        record[f"{source}_pct"] = _parse_float(pct_val.replace("%", ""))
        record[f"{source}_mw"] = _parse_float(out_val.replace(" MW", "").replace(",", ""))

    _validate_reading(record)
    return record


# The page normally shows an hour that is ~2 h old; allow generous slack either way.
MAX_READING_AGE = dt.timedelta(hours=12)
MAX_READING_AHEAD = dt.timedelta(hours=1)


def _validate_reading(record: dict, now: dt.datetime | None = None) -> None:
    """Raise IncompleteReadingError if the reading looks incomplete or mis-dated.

    The totals block can render after the per-fuel block; reading it too early
    yields None (or 0 generation). The page has also shown a date a day ahead
    (a reading stamped ~22 h in the future was once stored). Raising lets the
    retry reload the page.
    """
    missing = [f for f, _ in _SUMMARY_TEXT_FIELDS.values() if record.get(f) is None]
    if missing:
        raise IncompleteReadingError(f"Summary fields not populated: {missing}")
    if record["power_generated_mw"] <= 0:
        raise IncompleteReadingError(
            f"Implausible power_generated_mw={record['power_generated_mw']}"
        )
    now = now or dt.datetime.now(dt.timezone.utc)
    reading = dt.datetime.fromisoformat(record["timestamp"])
    if not now - MAX_READING_AGE <= reading <= now + MAX_READING_AHEAD:
        raise IncompleteReadingError(
            f"Reading time {record['timestamp']} is implausible relative to now ({now:%Y-%m-%dT%H:%MZ})"
        )


def _parse_timestamp(
    time_of_reading: str,
    today: dt.date | None = None,
    now: dt.datetime | None = None,
) -> str:
    """Convert 'Thu Oct 14, 8 AM - 9 AM' → ISO 8601 UTC datetime (page times are Eastern, DST-aware)."""
    # \s+ handles the double-space IESO uses before single-digit days ("Jan  5")
    m = re.match(r"\w+ (\w+)\s+(\d+), (\d+) (AM|PM)", time_of_reading)
    if not m:
        raise ValueError(f"Unexpected timeOfReading format: {time_of_reading!r}")
    month_str, day_str, hour_str, ampm = m.groups()
    hour = int(hour_str)
    if ampm == "PM" and hour != 12:
        hour += 12
    elif ampm == "AM" and hour == 12:
        hour = 0
    today = today or dt.date.today()
    month = dt.datetime.strptime(month_str, "%b").month
    year = today.year
    # Edge case: page shows December reading in January
    if today.month == 1 and month == 12:
        year -= 1
    return to_utc_iso(dt.datetime(year, month, int(day_str), hour), "eastern", now)


def _parse_float(val: str) -> float | None:
    try:
        return float(val.strip())
    except (ValueError, AttributeError):
        return None
