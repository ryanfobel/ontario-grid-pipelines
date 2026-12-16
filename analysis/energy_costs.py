"""Ontario TOU/ULO electricity and natural-gas cost models.

Used by notebooks/heating_costs.ipynb. Rates are the OEB's Nov 1 2026 values; the
electricity supply rates can be refreshed from the pipeline DB with
``load_electricity_rates``. Gas supply/delivery tariffs and electricity delivery
charges are not in the pipeline yet (see bead odc-dw8), so they are constants here
with their sources noted.

All prices are ¢/kWh (or ¢/m³ for gas) before HST unless a function says otherwise.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import numpy as np

# ── Electricity supply rates (OEB, effective 2026-11-01) ─────────────────────
DEFAULT_RATES = {
    "TOU": {"off": 9.1, "mid": 14.6, "on": 18.9},
    "ULO": {"ultra": 3.7, "wkend": 9.1, "mid": 14.6, "on": 37.7},
}

# Holidays when the lowest prices apply all day (OEB "Holiday schedule - TOU and
# ULO"). A holiday that falls on a weekend moves to the next weekday, so these
# are the observed dates. Covers the rate year 2026-11-01 .. 2027-10-31.
HOLIDAYS = frozenset(dt.date(*d) for d in [
    (2026, 12, 25), (2026, 12, 28),
    (2027, 1, 1), (2027, 2, 15), (2027, 3, 26), (2027, 5, 24), (2027, 7, 1),
    (2027, 8, 2), (2027, 9, 6), (2027, 10, 11),
])
RATE_YEAR = (dt.date(2026, 11, 1), dt.date(2027, 10, 31))


def load_electricity_rates(db_path: str, as_of: dt.date | None = None) -> dict:
    """Latest TOU/ULO supply rates from the pipeline DB (main_staging.stg_oeb_rates).

    Falls back to DEFAULT_RATES if the DB or table is unavailable.
    """
    try:
        import duckdb

        con = duckdb.connect(db_path, read_only=True)
        df = con.execute(
            "select effective_date, rate_type, rate_column, value_cents_per_kwh "
            "from main_staging.stg_oeb_rates "
            "where rate_type in ('Time-of-Use (TOU) rates', 'Ultra-Low Overnight (ULO)') "
            "and effective_date <= ?", [as_of or dt.date.today()],
        ).df()
        con.close()
        latest = df[df.effective_date == df.effective_date.max()]
        v = {(r.rate_type, r.rate_column.split(" (")[0].split(" price")[0]): r.value_cents_per_kwh
             for r in latest.itertuples()}
        t, u = "Time-of-Use (TOU) rates", "Ultra-Low Overnight (ULO)"
        return {
            "TOU": {"off": v[(t, "Off-Peak")], "mid": v[(t, "Mid-Peak")], "on": v[(t, "On-Peak")]},
            "ULO": {"ultra": v[(u, "Ultra-Low Overnight")], "wkend": v[(u, "Weekend Off-Peak")],
                    "mid": v[(u, "Mid-Peak")], "on": v[(u, "On-Peak")]},
        }
    except Exception:
        return DEFAULT_RATES


# ── Price schedules (OEB "Electricity rates" current-prices table) ──────────
def _is_off_day(day: dt.date) -> bool:
    return day.weekday() >= 5 or day in HOLIDAYS


def tou_price(day: dt.date, hour: int, rates: dict = DEFAULT_RATES) -> float:
    r = rates["TOU"]
    if _is_off_day(day) or hour >= 19 or hour < 7:
        return r["off"]
    winter = day.month >= 11 or day.month <= 4          # Nov 1 – Apr 30
    on_peak = (hour < 11 or hour >= 17) if winter else (11 <= hour < 17)
    return r["on"] if on_peak else r["mid"]


def ulo_price(day: dt.date, hour: int, rates: dict = DEFAULT_RATES) -> float:
    r = rates["ULO"]
    if hour >= 23 or hour < 7:
        return r["ultra"]
    if _is_off_day(day):
        return r["wkend"]
    return r["on"] if 16 <= hour < 21 else r["mid"]


def hourly_prices(plan: str, rates: dict = DEFAULT_RATES,
                  start: dt.date = RATE_YEAR[0], end: dt.date = RATE_YEAR[1]) -> np.ndarray:
    """Wall-clock hourly price array (23/25-hour DST days are treated as 24 h)."""
    fn = {"TOU": tou_price, "ULO": ulo_price}[plan]
    out, d = [], start
    while d <= end:
        out.extend(fn(d, h, rates) for h in range(24))
        d += dt.timedelta(days=1)
    return np.array(out)


# ── Peak shifting with storage ───────────────────────────────────────────────
def shifted_cost(prices: np.ndarray, storage_hours: float, eta: float = 1.0,
                 step: float = 0.1) -> float:
    """Minimum total cost (¢) of serving 1 kWh/h with ``storage_hours`` kWh of storage.

    The battery serves at most the full load in any hour, charges at any rate, loses
    energy on charge (round-trip efficiency ``eta``), and starts and ends empty.
    Solved exactly by dynamic programming over the state of charge.
    """
    n = int(round(storage_hours / step))
    if n == 0:
        return float(prices.sum())
    dmax = int(round(1 / step))
    s = np.arange(n + 1)
    delta = s[None, :] - s[:, None]                 # delta[i, j] = j - i
    mats = {}
    for p in np.unique(prices):
        c = np.where(delta >= 0, p * (1 + delta * step / eta), p * (1 + delta * step))
        mats[p] = np.where(delta < -dmax, np.inf, c)
    dp = np.full(n + 1, np.inf)
    dp[0] = 0.0
    for p in prices:
        dp = (dp[:, None] + mats[p]).min(axis=0)
    return float(dp[0])


def shifting_curve(plan: str, hours=range(0, 17), eta: float = 1.0,
                   rates: dict = DEFAULT_RATES) -> list[float]:
    """Average ¢/kWh for each storage size in ``hours``."""
    prices = hourly_prices(plan, rates)
    return [shifted_cost(prices, h, eta) / len(prices) for h in hours]


# ── Natural gas (Enbridge, effective 2026-10-01) ─────────────────────────────
KWH_PER_M3 = 37.9 / 3.6        # assumed 37.9 MJ/m³ (Enbridge's billed value not found)
FURNACE_EFFICIENCY = 0.95
# Typical monthly share of annual gas use, Jan..Dec (assumption, winter-heavy).
MONTHLY_SHARE = np.array([17, 15, 12, 8, 5, 3, 2.5, 2.5, 3, 6, 11, 15]) / 100


@dataclass(frozen=True)
class GasTariff:
    name: str
    typical_m3_per_year: float
    supply: float                       # ¢/m³ incl. gas-price adjustment (OEB QRAM)
    delivery_tiers: tuple               # ((block_m3_per_month, ¢/m³), ...)
    delivery_top: float                 # ¢/m³ above the last block
    extra: float = 0.0                  # transportation + cost adjustment, ¢/m³
    fixed_per_month: float = 0.0        # $
    sources: tuple = field(default=(), compare=False)

    def variable_cost(self, annual_m3: float | None = None) -> float:
        """Annual variable cost in $, applying monthly delivery blocks."""
        annual = annual_m3 or self.typical_m3_per_year
        total = annual * (self.supply + self.extra)
        for m3 in annual * MONTHLY_SHARE:
            rem = m3
            for size, rate in self.delivery_tiers:
                take = min(rem, size)
                total += take * rate
                rem -= take
            total += rem * self.delivery_top
        return total / 100

    @property
    def fixed_per_year(self) -> float:
        return self.fixed_per_month * 12

    @property
    def marginal_cents_per_m3(self) -> float:
        return self.supply + self.extra + self.delivery_top


UNION_SOUTH = GasTariff(
    "Union South (Rate M1)", 2200, supply=17.7009,
    delivery_tiers=((100, 8.7022), (150, 8.3477)), delivery_top=7.4325,
    fixed_per_month=28.91,
    sources=("https://www.oeb.ca/sites/default/files/qram-union-20261001-en.pdf",),
)
EGD_ZONE = GasTariff(
    "EGD zone (Rate 1)", 2400, supply=9.1080,
    delivery_tiers=((30, 14.2691), (55, 13.4308), (85, 12.7744)), delivery_top=12.2850,
    extra=5.4818 + 0.8983,              # transportation to Enbridge + cost adjustment
    fixed_per_month=27.69,
    sources=("https://www.oeb.ca/sites/default/files/qram-enbridge-20261001-en.pdf",),
)


def heat_kwh(annual_m3: float, efficiency: float = FURNACE_EFFICIENCY) -> float:
    return annual_m3 * KWH_PER_M3 * efficiency


# ── Electricity delivery add-ons (¢/kWh, volumetric, before OER and HST) ─────
# Toronto Hydro 2026 (verbatim from torontohydro.com/for-home/rates): transmission
# 2.241 + capacity-based recovery rider 0.048 + deferral rider 0.112 + WMS 0.53.
TORONTO_HYDRO_ADDON = 2.241 + 0.048 + 0.112 + 0.53
OER = 0.157                     # Ontario Electricity Rebate from 2026-11-01
HST = 1.13


def electricity_marginal(supply_cents: float, addon: float = TORONTO_HYDRO_ADDON,
                         oer: float = OER) -> float:
    """Marginal ¢/kWh after the OER (before HST)."""
    return (supply_cents + addon) * (1 - oer)


def heat_pump_annual(heat: float, cop: float, supply_cents: float,
                     addon: float = TORONTO_HYDRO_ADDON) -> float:
    """Incremental annual $ (incl. HST) to deliver ``heat`` kWh; fixed charges unchanged."""
    return heat / cop * electricity_marginal(supply_cents, addon) / 100 * HST


def gas_annual(tariff: GasTariff, disconnect: bool = True) -> float:
    """Annual gas $ incl. HST; the fixed charge is only counted if gas can be dropped."""
    fixed = tariff.fixed_per_year if disconnect else 0.0
    return (tariff.variable_cost() + fixed) * HST


def breakeven_cop(supply_cents: float, tariff: GasTariff, disconnect: bool = True,
                  addon: float = TORONTO_HYDRO_ADDON) -> float:
    heat = heat_kwh(tariff.typical_m3_per_year)
    gas = gas_annual(tariff, disconnect) / HST * 100       # ¢
    return heat * electricity_marginal(supply_cents, addon) / gas
