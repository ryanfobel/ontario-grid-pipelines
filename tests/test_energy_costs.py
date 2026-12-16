"""Tests for analysis.energy_costs (rate schedules, shifting model, gas tariffs)."""
import datetime as dt

import pytest

from analysis import energy_costs as ec


class TestSchedules:
    def test_tou_weekday_winter_and_summer(self):
        wed_jan, wed_jul = dt.date(2027, 1, 13), dt.date(2027, 7, 14)
        assert ec.tou_price(wed_jan, 8) == 18.9       # winter morning on-peak
        assert ec.tou_price(wed_jan, 13) == 14.6      # winter mid-day mid-peak
        assert ec.tou_price(wed_jul, 13) == 18.9      # summer mid-day on-peak
        assert ec.tou_price(wed_jul, 8) == 14.6
        assert ec.tou_price(wed_jul, 20) == 9.1

    def test_weekend_and_holiday_are_cheapest(self):
        assert ec.tou_price(dt.date(2027, 1, 16), 12) == 9.1       # Saturday
        assert ec.tou_price(dt.date(2027, 2, 15), 12) == 9.1       # Family Day
        assert ec.ulo_price(dt.date(2027, 2, 15), 17) == 9.1
        assert ec.ulo_price(dt.date(2027, 2, 15), 2) == 3.7

    def test_ulo_weekday_periods(self):
        d = dt.date(2027, 1, 13)
        assert [ec.ulo_price(d, h) for h in (3, 8, 17, 22, 23)] == [3.7, 14.6, 37.7, 14.6, 3.7]

    def test_rate_year_is_365_days(self):
        assert len(ec.hourly_prices("TOU")) == 365 * 24


class TestShifting:
    def test_zero_storage_is_flat_average(self):
        p = ec.hourly_prices("TOU")
        assert ec.shifted_cost(p, 0) == pytest.approx(p.sum())

    def test_tou_floor_is_off_peak_at_12h(self):
        avg = ec.shifting_curve("TOU", hours=[12])[0]
        assert avg == pytest.approx(9.1, abs=0.01)

    def test_ulo_floor_is_ultra_low_at_16h(self):
        assert ec.shifting_curve("ULO", hours=[16])[0] == pytest.approx(3.7, abs=0.01)

    def test_monotonic_and_efficiency_penalty(self):
        c = ec.shifting_curve("ULO", hours=range(0, 7))
        assert all(a >= b for a, b in zip(c, c[1:]))
        assert ec.shifting_curve("ULO", hours=[5], eta=0.9)[0] > c[5]

    def test_matches_reference_values(self):
        assert ec.shifting_curve("TOU", hours=[0])[0] == pytest.approx(11.72, abs=0.01)
        assert ec.shifting_curve("ULO", hours=[0])[0] == pytest.approx(13.11, abs=0.01)
        assert ec.shifting_curve("ULO", hours=[5])[0] == pytest.approx(7.90, abs=0.01)


class TestGas:
    def test_monthly_share_sums_to_one(self):
        assert ec.MONTHLY_SHARE.sum() == pytest.approx(1.0)

    def test_marginal_heat_cost(self):
        heat_c = ec.UNION_SOUTH.marginal_cents_per_m3 / ec.KWH_PER_M3 / ec.FURNACE_EFFICIENCY
        assert heat_c == pytest.approx(2.51, abs=0.01)

    def test_annual_cost_includes_fixed_only_if_disconnecting(self):
        keep = ec.gas_annual(ec.UNION_SOUTH, disconnect=False)
        gone = ec.gas_annual(ec.UNION_SOUTH, disconnect=True)
        assert gone - keep == pytest.approx(28.91 * 12 * ec.HST)
        assert gone == pytest.approx(1041, abs=3)

    def test_heat_pump_vs_gas_reference(self):
        heat = ec.heat_kwh(2200)
        assert ec.heat_pump_annual(heat, 3.0, 7.90) == pytest.approx(757, abs=3)

    def test_breakeven_cop_falls_when_disconnecting(self):
        keep = ec.breakeven_cop(7.90, ec.UNION_SOUTH, disconnect=False)
        gone = ec.breakeven_cop(7.90, ec.UNION_SOUTH, disconnect=True)
        assert gone < keep
        assert gone == pytest.approx(2.18, abs=0.02)
