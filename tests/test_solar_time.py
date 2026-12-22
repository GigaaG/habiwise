"""Local days, daylight saving, odd UTC offsets and polar sun in the solar forecast."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from _solar_support import clear, forecast

from habiwise.home import Coordinates
from habiwise.solar_forecast import (
    MIN_PEAK_POWER_W,
    AvailabilityStatus,
    IntervalState,
    SolarForecast,
    SubStep,
    forecast_solar,
    weather_from_forecast,
)
from habiwise.solar_geometry import SolarGeometry
from habiwise.solar_installation import parse_installation

HOUR = timedelta(hours=1)
INSTALLATION = parse_installation(
    {
        "inverters": [{"id": "inv", "ac_rating_w": 2000}],
        "arrays": [
            {
                "id": "roof",
                "inverter": "inv",
                "capacity_wp": 2000,
                "azimuth_deg": 180,
                "tilt_deg": 35,
            }
        ],
    }
)
# zone, latitude, longitude, local date
SITES = {
    "amsterdam-spring": ("Europe/Amsterdam", 52.1, 5.2, date(2026, 3, 29)),  # 23 h
    "amsterdam-autumn": ("Europe/Amsterdam", 52.1, 5.2, date(2026, 10, 25)),  # 25 h
    "kolkata": ("Asia/Kolkata", 28.6, 77.2, date(2026, 6, 21)),  # UTC+5:30
    "kathmandu": ("Asia/Kathmandu", 27.7, 85.3, date(2026, 12, 18)),  # UTC+5:45
    "adelaide-ends": ("Australia/Adelaide", -34.9, 138.6, date(2026, 4, 5)),  # 25 h
    "adelaide-starts": ("Australia/Adelaide", -34.9, 138.6, date(2026, 10, 4)),  # 23 h
    "tromso-midnight-sun": ("Europe/Oslo", 69.65, 18.96, date(2026, 6, 21)),
    "tromso-polar-night": ("Europe/Oslo", 69.65, 18.96, date(2026, 12, 21)),
    "oulu-short-day": ("Europe/Helsinki", 65.01, 25.47, date(2026, 12, 21)),
}


def _midnight(zone: ZoneInfo, day: date) -> datetime:
    return datetime.combine(day, time(), tzinfo=zone)


def _run(
    name: str, *, share: float = 1.0, offset: timedelta = timedelta(minutes=10)
) -> tuple[SolarForecast, SolarGeometry, ZoneInfo, date]:
    zone_name, latitude, longitude, day = SITES[name]
    zone = ZoneInfo(zone_name)
    geometry = SolarGeometry(Coordinates(latitude, longitude), zone)
    start = _midnight(zone, day).astimezone(UTC)
    retrieved = start - timedelta(minutes=90)
    data = forecast(retrieved, geometry, clear(share), hours=60)
    result = forecast_solar(
        INSTALLATION, geometry, weather_from_forecast(data), start + offset
    )
    return result, geometry, zone, day


def _day_steps(result: SolarForecast, zone: ZoneInfo, index: int) -> list[SubStep]:
    local = result.days[index].local_date
    return [
        step
        for item in result.intervals
        for step in item.clear_sky.sub_steps
        if step.midpoint.astimezone(zone).date() == local
    ]


@pytest.mark.parametrize("name", SITES)
def test_intervals_keep_the_native_hour_and_tile_time_without_gaps(name: str) -> None:
    result, _, _, _ = _run(name)
    assert result.native_resolution == HOUR
    for first, second in zip(result.intervals, result.intervals[1:], strict=False):
        assert first.end == second.start
    for item in result.intervals:
        assert item.duration == HOUR
        sub = item.clear_sky.sub_steps
        assert len(sub) == 6 and {s.end - s.start for s in sub} == {HOUR / 6}


@pytest.mark.parametrize("name", SITES)
def test_each_local_day_has_its_true_length_whatever_the_utc_offset(name: str) -> None:
    result, _, zone, day = _run(name)
    for index in (0, 1):
        local = day + timedelta(days=index)
        length = _midnight(zone, local + timedelta(days=1)).astimezone(UTC) - _midnight(
            zone, local
        ).astimezone(UTC)
        covered = sum(
            (s.end - s.start for s in _day_steps(result, zone, index)), timedelta()
        )
        # Sub-steps are assigned by midpoint, so a day boundary inside an hour
        # is resolved to within half a sub-step (5 minutes).
        assert abs(covered - length) <= timedelta(minutes=5)
    assert result.days[0].local_date == day


@pytest.mark.parametrize(("name", "hours"), [
    ("amsterdam-spring", 23), ("amsterdam-autumn", 25),
    ("adelaide-ends", 25), ("adelaide-starts", 23),
])  # fmt: skip
def test_daylight_saving_days_are_23_or_25_hours(name: str, hours: int) -> None:
    result, _, zone, _ = _run(name)
    covered = sum((s.end - s.start for s in _day_steps(result, zone, 0)), timedelta())
    assert covered == hours * HOUR


@pytest.mark.parametrize("name", ["kolkata", "kathmandu", "adelaide-ends"])
def test_an_interval_crossing_local_midnight_is_split_between_the_days(
    name: str,
) -> None:
    result, _, zone, day = _run(name)
    crossing = [
        item
        for item in result.intervals
        if len({s.midpoint.astimezone(zone).date() for s in item.clear_sky.sub_steps})
        > 1
    ]
    assert crossing
    # The same interval's energy is shared exactly, never counted twice or lost.
    total = sum(i.expected.ac_energy_wh for i in result.intervals if i.expected)
    shares = 0.0
    for item in result.intervals:
        assert item.expected
        for step in item.expected.sub_steps:
            if step.midpoint.astimezone(zone).date() in (
                day,
                day + timedelta(days=1),
            ):
                shares += step.ac_power_w * step.hours
    assert shares <= total + 1e-9
    days = sum(d.covered_energy_wh or 0.0 for d in result.days)
    assert days == pytest.approx(shares)


@pytest.mark.parametrize("name", SITES)
def test_energy_is_conserved_and_complete_weather_gives_complete_days(
    name: str,
) -> None:
    result, _, _, _ = _run(name)
    for item in result.intervals:
        for output in (item.expected, item.clear_sky):
            assert output is not None
            assert sum(
                s.ac_power_w * s.hours for s in output.sub_steps
            ) == pytest.approx(output.ac_energy_wh)
    for day in result.days:
        assert day.complete and day.full_day_energy_wh == day.covered_energy_wh
        assert sum(a.ac_energy_wh for a in day.arrays) == pytest.approx(
            day.covered_energy_wh or 0.0
        )
    assert result.availability.status is AvailabilityStatus.AVAILABLE


@pytest.mark.parametrize("name", SITES)
def test_an_interval_with_any_daylight_is_never_classified_as_dark(name: str) -> None:
    result, geometry, _, _ = _run(name)
    for item in result.intervals:
        highest = max(
            geometry.position_at(item.start + timedelta(minutes=minute)).elevation_deg
            for minute in range(0, 61)
        )
        if highest > 0:
            assert item.state is not IntervalState.NIGHT, item.start
        else:
            assert item.state is IntervalState.NIGHT, item.start


def test_continuous_daylight_has_no_night_hours() -> None:
    result, _, zone, _ = _run("tromso-midnight-sun")
    today = [i for i in result.intervals if i.start.astimezone(zone).date().day == 21]
    assert today and all(i.state is IntervalState.ESTIMATED for i in today)
    assert result.days[0].complete and (result.days[0].covered_energy_wh or 0) > 0


def test_polar_night_is_a_complete_day_of_zero_not_an_unknown() -> None:
    result, _, _, _ = _run("tromso-polar-night")
    assert all(i.state is IntervalState.NIGHT for i in result.intervals)
    day = result.days[0]
    assert day.complete and day.full_day_energy_wh == 0.0
    assert day.clear_sky_energy_wh == 0.0 and day.peak is None


def test_a_very_short_winter_day_still_produces_energy() -> None:
    result, _, _, _ = _run("oulu-short-day")
    lit = [i for i in result.intervals if i.state is IntervalState.ESTIMATED]
    assert 1 <= len(lit) <= 14
    assert all(
        (i.expected and i.expected.ac_energy_wh >= 0) and i.clear_sky.ac_energy_wh >= 0
        for i in lit
    )
    assert (result.days[0].full_day_energy_wh or 0) > 0


def test_peak_advice_looks_ahead_and_never_points_at_a_passed_hour() -> None:
    zone_name, latitude, longitude, day = SITES["amsterdam-autumn"]
    zone = ZoneInfo(zone_name)
    geometry = SolarGeometry(Coordinates(latitude, longitude), zone)
    start = _midnight(zone, date(2026, 6, 21)).astimezone(UTC)
    data = forecast(start - timedelta(minutes=90), geometry, clear(), hours=60)
    weather = weather_from_forecast(data)
    morning = forecast_solar(INSTALLATION, geometry, weather, start + 8 * HOUR)
    evening = forecast_solar(INSTALLATION, geometry, weather, start + 17 * HOUR)
    night = forecast_solar(INSTALLATION, geometry, weather, start + 22 * HOUR)
    full = morning.days[0].peak
    assert full is not None and morning.days[0].remaining_peak == full
    # After the midday peak the full-day peak is in the past; the next peak is not.
    assert evening.days[0].peak == full and full.end < start + 17 * HOUR
    ahead = evening.days[0].remaining_peak
    assert ahead is not None and ahead.end > start + 17 * HOUR
    assert ahead.ac_power_w < full.ac_power_w
    assert night.days[0].remaining_peak is None
    assert night.days[0].remaining_energy_wh == 0.0
    assert night.days[1].remaining_peak is not None


def test_daily_quantities_stay_separate_for_a_partly_covered_day() -> None:
    zone = ZoneInfo("Europe/Amsterdam")
    geometry = SolarGeometry(Coordinates(52.1, 5.2), zone)
    now = datetime(2026, 6, 21, 12, 30, tzinfo=UTC)
    data = forecast(now, geometry, clear(0.6))
    result = forecast_solar(INSTALLATION, geometry, weather_from_forecast(data), now)
    today, tomorrow = result.days
    assert not today.complete and today.full_day_energy_wh is None
    assert today.covered_energy_wh is not None and today.remaining_complete
    assert today.remaining_energy_wh is not None
    assert today.remaining_energy_wh <= today.covered_energy_wh
    assert today.covered_energy_wh < today.clear_sky_energy_wh
    assert (
        tomorrow.complete and tomorrow.full_day_energy_wh == tomorrow.covered_energy_wh
    )
    assert tomorrow.full_day_energy_wh is not None
    assert tomorrow.clear_sky_energy_wh > tomorrow.full_day_energy_wh


def _winter(share: float) -> tuple[SolarForecast, SolarGeometry, datetime]:
    zone = ZoneInfo("Europe/Amsterdam")
    geometry = SolarGeometry(Coordinates(52.1, 5.2), zone)
    start = _midnight(zone, date(2026, 12, 18)).astimezone(UTC)
    data = forecast(start - timedelta(minutes=90), geometry, clear(share), hours=60)
    return (
        forecast_solar(INSTALLATION, geometry, weather_from_forecast(data), start),
        geometry,
        start,
    )


def test_next_peak_ignores_the_elapsed_part_of_the_sunset_hour() -> None:
    result, geometry, start = _winter(0.5)
    weather = weather_from_forecast(
        forecast(start - timedelta(minutes=90), geometry, clear(0.5), hours=60)
    )
    steps = [
        s
        for item in result.intervals
        if item.expected
        for s in item.expected.sub_steps
        if s.ac_power_w >= MIN_PEAK_POWER_W and s.end <= start + timedelta(days=1)
    ]
    last = steps[-1]
    before = forecast_solar(INSTALLATION, geometry, weather, last.start)
    after = forecast_solar(INSTALLATION, geometry, weather, last.end)
    assert before.days[0].remaining_peak is not None
    assert before.days[0].remaining_peak.ac_power_w >= MIN_PEAK_POWER_W
    # The next hour is still going, with a trace of output below the display
    # threshold, but nothing worth calling a peak is left.
    tail = [
        s
        for i in after.intervals
        if i.expected and i.end > last.end
        for s in i.expected.sub_steps
        if s.end > last.end and s.midpoint.astimezone(UTC).day == 18
    ]
    assert tail and all(s.ac_power_w < MIN_PEAK_POWER_W for s in tail)
    assert after.days[0].remaining_peak is None
    assert after.days[0].peak is not None  # the whole-day peak stays visible
    assert (after.days[0].remaining_energy_wh or 0.0) < 1.0


def test_a_heavily_overcast_day_gives_small_numbers_without_inventing_a_peak() -> None:
    gloom, _, _ = _winter(0.01)
    day = gloom.days[0]
    assert day.complete and day.full_day_energy_wh is not None
    # Weak light is lost at the inverter's low-load end, as the PVWatts curve has it,
    # so AC can be zero while the arrays still produce DC.
    assert day.arrays[0].dc_energy_wh > 0
    assert day.full_day_energy_wh < 0.02 * day.clear_sky_energy_wh
    assert day.peak is None or day.peak.ac_power_w < 20.0
    assert day.clear_sky_energy_wh > 10 * day.arrays[0].dc_energy_wh


def test_minimum_peak_power_is_not_reported_as_a_peak() -> None:
    nothing, _, _ = _winter(0.0001)
    assert nothing.days[0].peak is None and nothing.days[0].remaining_peak is None
    assert nothing.days[0].full_day_energy_wh is not None
