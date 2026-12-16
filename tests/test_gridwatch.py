"""Tests for gridwatch source parsing logic."""
import pytest

from pipelines.gridwatch.source import (
    IncompleteReadingError,
    _parse_float,
    _parse_timestamp,
    _validate_reading,
)


class TestTimestampParsing:
    @pytest.mark.parametrize("raw,expected", [
        ("Thu Oct 14, 8 AM - 9 AM",  "2026-10-14T12:00:00+00:00"),
        ("Mon Jan  5, 12 PM - 1 PM", "2026-01-05T17:00:00+00:00"),
        ("Wed Jun  1, 12 AM - 1 AM", "2026-06-01T04:00:00+00:00"),
        ("Fri Dec 31, 11 PM - 12 AM","2027-01-01T04:00:00+00:00"),
    ])
    def test_parse(self, raw, expected):
        import datetime
        # Pass a fixed "today" directly to avoid monkeypatching datetime
        result = _parse_timestamp(raw, today=datetime.date(2026, 6, 19))
        assert result == expected

    def test_invalid_raises(self):
        with pytest.raises(ValueError, match="Unexpected"):
            _parse_timestamp("not a valid string")


class TestParseFloat:
    def test_numeric_string(self):
        assert _parse_float("1234.5") == pytest.approx(1234.5)

    def test_strips_whitespace(self):
        assert _parse_float("  42.0  ") == pytest.approx(42.0)

    def test_empty_string_returns_none(self):
        assert _parse_float("") is None

    def test_non_numeric_returns_none(self):
        assert _parse_float("N/A") is None


class TestValidateReading:
    GOOD = {
        "power_generated_mw": 19000.0,
        "ontario_demand_mw": 16000.0,
        "total_emissions_tonnes": 700.0,
        "co2e_intensity_gco2_per_kwh": 36.0,
    }

    def test_complete_reading_passes(self):
        _validate_reading(self.GOOD)

    @pytest.mark.parametrize("field", list(GOOD))
    def test_missing_field_raises(self, field):
        with pytest.raises(IncompleteReadingError, match=field):
            _validate_reading({**self.GOOD, field: None})

    def test_zero_generation_raises(self):
        with pytest.raises(IncompleteReadingError, match="Implausible"):
            _validate_reading({**self.GOOD, "power_generated_mw": 0.0})


class TestTimeutil:
    def test_eastern_rule_uses_dst_offsets(self):
        import datetime
        from pipelines.timeutil import to_utc_iso
        assert to_utc_iso(datetime.datetime(2026, 7, 1, 9)) == "2026-07-01T13:00:00+00:00"
        assert to_utc_iso(datetime.datetime(2026, 1, 1, 9)) == "2026-01-01T14:00:00+00:00"

    def test_est_fixed_ignores_dst(self):
        import datetime
        from pipelines.timeutil import to_utc_iso
        for month in (1, 7):
            assert to_utc_iso(datetime.datetime(2026, month, 1, 9), "est_fixed") == (
                f"2026-0{month}-01T14:00:00+00:00")

    def test_fall_back_hour_picks_instant_closest_to_now(self):
        import datetime
        from pipelines.timeutil import UTC, to_utc_iso
        wall = datetime.datetime(2026, 11, 1, 1)           # occurs at 05:00Z (EDT) and 06:00Z (EST)
        early = datetime.datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
        late = datetime.datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
        assert to_utc_iso(wall, "eastern", early) == "2026-11-01T05:00:00+00:00"
        assert to_utc_iso(wall, "eastern", late) == "2026-11-01T06:00:00+00:00"

    def test_unknown_rule_raises(self):
        import datetime
        import pytest
        from pipelines.timeutil import to_utc_iso
        with pytest.raises(ValueError):
            to_utc_iso(datetime.datetime(2026, 1, 1), "mars")
