from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from _solar_support import DECEMBER, JUNE, SYDNEY, Sky, clear, forecast

from habiwise.home import Coordinates
from habiwise.solar_forecast import (
    AvailabilityStatus,
    DayForecast,
    Freshness,
    IntervalState,
    SolarForecast,
    UnknownReason,
    WeatherHour,
    WeatherInput,
    forecast_solar,
    weather_from_forecast,
    weather_from_record,
)
from habiwise.solar_geometry import SolarGeometry
from habiwise.solar_installation import SolarInstallation, parse_installation

AMSTERDAM = SolarGeometry(Coordinates(52.1, 5.2), ZoneInfo("Europe/Amsterdam"))
SYDNEY_GEOMETRY = SolarGeometry(SYDNEY, ZoneInfo("Australia/Sydney"))
HOUR = timedelta(hours=1)


def _install(*arrays: dict[str, Any], inverters: Any = None) -> SolarInstallation:
    # By default the inverter is sized to the arrays, as in a real installation;
    # the PVWatts inverter curve loses a lot at very low load.
    rating = sum(array.get("capacity_wp", 1000) for array in arrays)
    return parse_installation(
        {
            "inverters": inverters or [{"id": "inv", "ac_rating_w": rating}],
            "arrays": [
                {"id": f"a{index}", "inverter": "inv", "capacity_wp": 1000} | array
                for index, array in enumerate(arrays)
            ],
        }
    )


def _array(azimuth: float, tilt: float, **more: Any) -> dict[str, Any]:
    return {"azimuth_deg": azimuth, "tilt_deg": tilt} | more


def _run(
    installation: SolarInstallation,
    sky: Sky | None = None,
    *,
    now: datetime = JUNE,
    geometry: SolarGeometry = AMSTERDAM,
    **weather: Any,
) -> SolarForecast:
    data = forecast(now, geometry, sky or clear(), **weather)
    return forecast_solar(installation, geometry, weather_from_forecast(data), now)


def _today(result: SolarForecast) -> DayForecast:
    return result.days[0]


def _energy(result: SolarForecast, day: int = 0) -> float:
    value = result.days[day].covered_energy_wh
    assert value is not None
    return value


def _peak_hour(result: SolarForecast) -> int:
    peak = _today(result).peak
    assert peak is not None
    return peak.start.astimezone(AMSTERDAM.timezone).hour


def test_orientation_moves_the_peak_through_the_day() -> None:
    east = _run(_install(_array(90, 35)))
    south = _run(_install(_array(180, 35)))
    west = _run(_install(_array(270, 35)))
    assert _peak_hour(east) < _peak_hour(south) < _peak_hour(west)
    # Solar noon is about 13:40 local summer time at this longitude.
    assert _peak_hour(east) <= 11 and _peak_hour(west) >= 15
    # East and west mirror each other around solar noon, so their days match.
    assert _energy(east) == pytest.approx(_energy(west), rel=0.03)


def test_north_facing_array_gets_far_less_than_south_in_the_north_but_more_in_the_south() -> (
    None
):
    north, south = _array(0, 30), _array(180, 30)
    # In December the sun stays in the southern sky at 52°N.
    assert _energy(_run(_install(north), now=DECEMBER)) < 0.5 * _energy(
        _run(_install(south), now=DECEMBER)
    )
    # Winter in Sydney: the midday sun is in the northern sky.
    now = datetime(2026, 6, 20, 14, 30, tzinfo=UTC)
    in_sydney = _run(_install(north), now=now, geometry=SYDNEY_GEOMETRY)
    away_from_sun = _run(_install(south), now=now, geometry=SYDNEY_GEOMETRY)
    assert _energy(in_sydney) > 2.0 * _energy(away_from_sun)


def test_flat_tilted_and_vertical_panels_follow_the_season() -> None:
    flat, tilted, vertical = (_array(180, tilt) for tilt in (0, 35, 90))
    june = {name: _energy(_run(_install(a))) for name, a in
            (("flat", flat), ("tilted", tilted), ("vertical", vertical))}  # fmt: skip
    december = {name: _energy(_run(_install(a), now=DECEMBER)) for name, a in
                (("flat", flat), ("tilted", tilted), ("vertical", vertical))}  # fmt: skip
    assert june["flat"] > june["vertical"]
    assert december["vertical"] > december["flat"]
    assert december["tilted"] > december["flat"]
    assert june["tilted"] > 3 * december["tilted"]


def test_clear_sky_day_is_physically_plausible_for_one_kilowatt_peak() -> None:
    # Loose plausibility bounds, not validation: a clear June day at 52°N gives
    # roughly 5 to 8 kWh per kWp on a south roof.
    energy = _energy(_run(_install(_array(180, 35))))
    assert 5_000 < energy < 8_000


def test_weather_series_equals_clear_sky_series_under_clear_weather_and_reference_conditions() -> (
    None
):
    result = _run(
        _install(_array(180, 35), _array(90, 20, mounting="open_rack")),
        temperature=20.0,
        wind_kmh=3.6,
    )
    for day in result.days:
        # Equal up to the hour-mean smoothing in the sunrise and sunset hours.
        assert day.covered_energy_wh == pytest.approx(day.clear_sky_energy_wh, rel=0.01)
    assert _today(result).peak is not None
    clear_sky_peak, peak = _today(result).clear_sky_peak, _today(result).peak
    assert (
        clear_sky_peak
        and peak
        and (clear_sky_peak.start, clear_sky_peak.end)
        == (
            peak.start,
            peak.end,
        )
    )


def test_cloud_effects_come_only_from_forecast_irradiance() -> None:
    install = _install(_array(180, 35))
    clear_day = _energy(_run(install, clear(1.0)))
    half = _energy(_run(install, clear(0.5)))
    # No extra cloud multiplier: halving irradiance halves production up to the
    # small temperature and incidence effects.
    assert half == pytest.approx(0.5 * clear_day, rel=0.1)
    assert half < clear_day


def test_diffuse_light_is_symmetric_while_direct_light_follows_the_sun() -> None:
    install = _install(_array(90, 35), _array(270, 35))

    def diffuse(end: datetime, geometry: SolarGeometry) -> tuple[float, float, float]:
        up = geometry.position_at(end - timedelta(minutes=30)).elevation_deg > 5
        return (150.0, 0.0, 150.0) if up else (0.0, 0.0, 0.0)

    overcast = _run(install, diffuse)
    east, west = (array.ac_energy_wh for array in _today(overcast).arrays)
    assert east == pytest.approx(west, rel=1e-9) and east > 0
    sunny = _run(install, clear())
    morning = next(
        item for item in sunny.intervals if item.start.hour == 5 and item.expected
    )
    assert morning.expected is not None
    assert morning.expected.arrays[0].ac_power_w > morning.expected.arrays[1].ac_power_w


def test_night_is_zero_with_or_without_weather_and_daylight_without_weather_is_unknown() -> (
    None
):
    install = _install(_array(180, 35))
    with_weather = _run(install)
    without = forecast_solar(install, AMSTERDAM, None, JUNE, missing="not-refreshed")
    night = [item for item in without.intervals if item.state is IntervalState.NIGHT]
    assert night and all(
        item.expected is not None and item.expected.ac_energy_wh == 0 for item in night
    )
    daylight = [i for i in without.intervals if i.state is IntervalState.UNKNOWN]
    assert daylight and all(
        i.unknown_reason is UnknownReason.NO_WEATHER for i in daylight
    )
    assert all(i.expected is None for i in daylight)
    assert without.availability.status is AvailabilityStatus.UNAVAILABLE
    assert without.availability.reason == "not-refreshed"
    assert _today(without).covered_energy_wh is None
    # The clear-sky reference never needs weather.
    assert (
        _today(without).clear_sky_energy_wh == _today(with_weather).clear_sky_energy_wh
    )
    assert [i.state for i in without.intervals if i.state is IntervalState.NIGHT] == [
        i.state for i in with_weather.intervals if i.state is IntervalState.NIGHT
    ]


def test_irradiance_reported_at_night_does_not_create_production() -> None:
    install = _install(_array(180, 35))
    result = _run(install, lambda end, geometry: (20.0, 0.0, 20.0))
    night = [i for i in result.intervals if i.state is IntervalState.NIGHT]
    assert night and all(
        i.expected is not None and i.expected.ac_energy_wh == 0 for i in night
    )


def test_hot_modules_produce_less_than_cold_ones_by_a_plausible_margin() -> None:
    install = _install(_array(180, 35))
    cold = _energy(_run(install, temperature=0.0))
    hot = _energy(_run(install, temperature=35.0))
    assert cold > hot
    assert 0.08 < (cold - hot) / cold < 0.2


def test_mounting_changes_cell_temperature_and_the_open_rack_runs_cooler() -> None:
    open_rack = _run(_install(_array(180, 35, mounting="open_rack")))
    close = _run(_install(_array(180, 35, mounting="close_mount")))
    assert _energy(open_rack) > _energy(close)
    noon = next(i for i in open_rack.intervals if i.start.hour == 10 and i.expected)
    close_noon = next(i for i in close.intervals if i.start.hour == 10 and i.expected)
    assert noon.expected and close_noon.expected
    cool, warm = noon.expected.arrays[0], close_noon.expected.arrays[0]
    assert cool.cell_temperature_c is not None and warm.cell_temperature_c is not None
    assert cool.cell_temperature_c < warm.cell_temperature_c


def _shared() -> SolarInstallation:
    return _install(
        _array(180, 30, capacity_wp=3000),
        _array(200, 30, capacity_wp=2000),
        inverters=[{"id": "inv", "ac_rating_w": 3000}],
    )


def _independent() -> SolarInstallation:
    return parse_installation(
        {
            "inverters": [
                {"id": "one", "ac_rating_w": 3000},
                {"id": "two", "ac_rating_w": 3000},
            ],
            "arrays": [
                {"id": "a0", "inverter": "one", "capacity_wp": 3000} | _array(180, 30),
                {"id": "a1", "inverter": "two", "capacity_wp": 2000} | _array(200, 30),
            ],
        }
    )


def test_arrays_sharing_an_inverter_clip_together_not_separately() -> None:
    shared, independent = _run(_shared()), _run(_independent())
    assert all(
        i.expected.ac_power_w <= 3000 + 1e-9 for i in shared.intervals if i.expected
    )
    assert (
        max(i.expected.ac_power_w for i in independent.intervals if i.expected) > 3000
    )
    assert _energy(independent) > _energy(shared)
    clipped = sum(i.expected.clipped_energy_wh for i in shared.intervals if i.expected)
    assert clipped > 0
    assert (
        sum(i.expected.clipped_energy_wh for i in independent.intervals if i.expected)
        < clipped
    )


def test_shared_inverter_output_is_allocated_by_dc_contribution_and_conserved() -> None:
    result = _run(_shared())
    noon = next(i for i in result.intervals if i.start.hour == 11 and i.expected)
    assert noon.expected is not None
    first, second = noon.expected.arrays
    inverter = noon.expected.inverters[0]
    assert first.ac_power_w + second.ac_power_w == pytest.approx(inverter.ac_power_w)
    # Allocation happens per 10-minute step, so hourly means agree only closely.
    assert first.ac_power_w / second.ac_power_w == pytest.approx(
        first.dc_power_w / second.dc_power_w, rel=1e-3
    )
    assert inverter.dc_input_w == pytest.approx(first.dc_power_w + second.dc_power_w)
    assert inverter.clipped_energy_wh > 0 and first.dc_power_w > first.ac_power_w


def test_energy_is_power_times_elapsed_time_and_sums_consistently() -> None:
    result = _run(_install(_array(90, 30), _array(270, 30)))
    for item in result.intervals:
        assert item.duration == HOUR
        output = item.expected
        assert output is not None
        assert output.ac_energy_wh == pytest.approx(output.ac_power_w * 1.0)
        assert sum(
            step.ac_power_w * step.hours for step in output.sub_steps
        ) == pytest.approx(output.ac_energy_wh)
        assert sum(a.ac_energy_wh for a in output.arrays) == pytest.approx(
            output.ac_energy_wh
        )
    for day in result.days:
        members = [
            i
            for i in result.intervals
            if (i.start + HOUR / 2).astimezone(AMSTERDAM.timezone).date()
            == day.local_date
        ]
        assert day.covered_energy_wh == pytest.approx(
            sum(i.expected.ac_energy_wh for i in members if i.expected)
        )
        assert sum(a.ac_energy_wh for a in day.arrays) == pytest.approx(
            day.covered_energy_wh or 0
        )


def test_remaining_production_counts_only_energy_after_now() -> None:
    install = _install(_array(180, 35))
    now = datetime(2026, 6, 21, 8, 30, tzinfo=UTC)  # mid-interval, 10:30 local
    data = forecast(JUNE, AMSTERDAM, clear())
    result = forecast_solar(install, AMSTERDAM, weather_from_forecast(data), now)
    item = next(i for i in result.intervals if i.start == now - timedelta(minutes=30))
    assert item.expected is not None
    assert item.remaining_ac_energy_wh(item.start) == item.expected.ac_energy_wh
    assert item.remaining_ac_energy_wh(item.end) == 0.0
    assert item.remaining_ac_energy_wh(now) == pytest.approx(
        sum(step.ac_power_w * step.hours for step in item.expected.sub_steps[3:])
    )
    after = sum(
        i.expected.ac_energy_wh
        for i in result.intervals
        if i.start >= item.end
        and i.expected
        and (i.start + HOUR / 2).astimezone(AMSTERDAM.timezone).date()
        == _today(result).local_date
    )
    assert _today(result).remaining_energy_wh == pytest.approx(
        after + item.remaining_ac_energy_wh(now)  # type: ignore[operator]
    )
    assert _today(result).remaining_complete


def test_missing_irradiance_is_unknown_not_zero_and_the_day_is_partial() -> None:
    install = _install(_array(180, 35))
    data = forecast(JUNE, AMSTERDAM, clear())
    weather = weather_from_forecast(data)
    holes = {
        hour.valid_at
        for hour in weather.hours
        if hour.valid_at.hour == 10 and hour.valid_at.day == 21
    }
    broken = WeatherInput(
        weather.provider,
        weather.model,
        weather.retrieved_at,
        tuple(
            WeatherHour(
                h.valid_at,
                None,
                h.dni_w_m2,
                h.dhi_w_m2,
                h.temperature_c,
                h.wind_speed_ms,
            )
            if h.valid_at in holes
            else h
            for h in weather.hours
        ),
    )
    whole = forecast_solar(install, AMSTERDAM, weather, JUNE)
    result = forecast_solar(install, AMSTERDAM, broken, JUNE)
    unknown = [i for i in result.intervals if i.state is IntervalState.UNKNOWN]
    assert [i.end for i in unknown] == sorted(holes)
    assert unknown[0].unknown_reason is UnknownReason.MISSING_IRRADIANCE
    assert unknown[0].expected is None and unknown[0].clear_sky.ac_energy_wh > 0
    today, reference = _today(result), _today(whole)
    assert not today.complete and today.unknown_intervals == 1
    assert (
        today.covered_energy_wh is not None and reference.covered_energy_wh is not None
    )
    assert today.covered_energy_wh < reference.covered_energy_wh
    assert not today.remaining_complete
    assert result.days[1].complete
    assert result.availability.status is AvailabilityStatus.PARTIAL
    assert whole.availability.status is AvailabilityStatus.AVAILABLE


def test_missing_temperature_or_wind_makes_daylight_unknown() -> None:
    result = _run(_install(_array(180, 35)), temperature=None)
    daylight = [i for i in result.intervals if i.state is IntervalState.UNKNOWN]
    assert daylight
    assert {i.unknown_reason for i in daylight} == {UnknownReason.MISSING_AMBIENT}
    assert _today(result).covered_energy_wh is None


def test_a_short_forecast_window_leaves_the_later_day_incomplete() -> None:
    result = _run(_install(_array(180, 35)), hours=30)
    assert _today(result).complete
    tomorrow = result.days[1]
    assert not tomorrow.complete and tomorrow.unknown_intervals > 0
    assert (
        tomorrow.covered_energy_wh is not None
        and tomorrow.covered_energy_wh < tomorrow.clear_sky_energy_wh
    )
    unknown = [i for i in result.intervals if i.state is IntervalState.UNKNOWN]
    assert {i.unknown_reason for i in unknown} == {UnknownReason.NOT_IN_FORECAST}
    assert result.availability.status is AvailabilityStatus.PARTIAL


def test_elapsed_daylight_outside_the_stored_forecast_is_incomplete_not_zero() -> None:
    now = datetime(2026, 6, 21, 12, 30, tzinfo=UTC)
    data = forecast(now, AMSTERDAM, clear())
    result = forecast_solar(
        _install(_array(180, 35)), AMSTERDAM, weather_from_forecast(data), now
    )
    today = _today(result)
    assert not today.complete and today.remaining_complete
    assert result.availability.status is AvailabilityStatus.AVAILABLE
    assert today.covered_energy_wh is not None
    assert today.covered_energy_wh < today.clear_sky_energy_wh


@pytest.mark.parametrize(
    ("date", "hours", "grid"),
    [((2026, 3, 29), 23, 47), ((2026, 10, 25), 25, 49), ((2026, 6, 21), 24, 48)],
)
def test_local_days_follow_daylight_saving_without_special_cases(
    date: tuple[int, int, int], hours: int, grid: int
) -> None:
    zone = AMSTERDAM.timezone
    now = datetime(*date, 12, tzinfo=zone)
    result = forecast_solar(_install(_array(180, 35)), AMSTERDAM, None, now)
    assert len(result.intervals) == grid
    assert all(i.duration == HOUR for i in result.intervals)
    first = result.intervals[0].start.astimezone(zone)
    assert (first.hour, first.minute) == (0, 0)
    today = [
        i
        for i in result.intervals
        if (i.start + HOUR / 2).astimezone(zone).date() == result.days[0].local_date
    ]
    assert len(today) == hours
    assert today[-1].end - today[0].start == hours * HOUR
    assert result.days[0].clear_sky_energy_wh == pytest.approx(
        sum(i.clear_sky.ac_energy_wh for i in today)
    )
    assert result.days[1].local_date == result.days[0].local_date + timedelta(days=1)


def test_freshness_expiry_and_missing_inputs_are_distinguished() -> None:
    install = _install(_array(180, 35))
    data = forecast(JUNE, AMSTERDAM, clear())
    weather = weather_from_forecast(data)

    def run(now: datetime) -> SolarForecast:
        return forecast_solar(install, AMSTERDAM, weather, now)

    fresh = run(JUNE + timedelta(hours=2) - timedelta(minutes=30))
    assert fresh.weather is not None and fresh.weather.freshness is Freshness.FRESH
    stale = run(JUNE + timedelta(hours=2, minutes=1))
    assert stale.weather is not None and stale.weather.freshness is Freshness.STALE
    assert stale.availability.status is not AvailabilityStatus.UNAVAILABLE
    expired = run(weather.hours[-1].valid_at + timedelta(minutes=1))
    assert expired.availability.reason == "weather-expired"
    assert (
        expired.weather is not None
        and expired.weather.freshness is Freshness.UNAVAILABLE
    )
    assert all(
        i.expected is None
        for i in expired.intervals
        if i.state is IntervalState.UNKNOWN
    )
    none = forecast_solar(None, AMSTERDAM, weather, JUNE)
    assert none.availability.reason == "installation-missing" and not none.intervals
    moved = forecast_solar(install, AMSTERDAM, None, JUNE, missing="home-changed")
    assert moved.availability.reason == "home-changed"
    blank = WeatherInput(
        weather.provider,
        weather.model,
        weather.retrieved_at,
        tuple(
            WeatherHour(h.valid_at, None, None, None, 5.0, 1.0) for h in weather.hours
        ),
    )
    assert (
        forecast_solar(install, AMSTERDAM, blank, JUNE).availability.reason
        == "weather-without-irradiance"
    )


def test_provenance_keeps_retrieval_distinct_from_the_unknown_model_run() -> None:
    install = _install(_array(180, 35))
    data = forecast(JUNE, AMSTERDAM, clear())
    result = forecast_solar(install, AMSTERDAM, weather_from_forecast(data), JUNE)
    assert result.weather is not None
    assert result.weather.retrieved_at == JUNE
    assert result.weather.model_initialized_at is None
    assert result.created_at == JUNE
    assert result.native_resolution == HOUR
    assert result.installation_fingerprint == install.fingerprint
    assert result.capacity_wp == 1000 and result.ac_rating_w == 1000
    assert result.method and result.version
    initialised = datetime(2026, 6, 20, 21, 0, tzinfo=UTC)
    from dataclasses import replace

    stamped = replace(data, model_initialized_at=initialised)
    assert weather_from_forecast(stamped).model_initialized_at == initialised


def test_forecast_window_spans_the_first_to_the_last_stored_hour() -> None:
    data = forecast(JUNE, AMSTERDAM, clear())
    result = forecast_solar(
        _install(_array(180, 35)), AMSTERDAM, weather_from_forecast(data), JUNE
    )
    assert result.valid_from == data.hourly[0].valid_at - HOUR
    assert result.valid_until == data.hourly[-1].valid_at


def test_assumptions_list_everything_the_user_did_not_confirm() -> None:
    install = _install(
        _array(
            180,
            0,
            tilt_deg={"value": 35, "source": "estimated", "basis": "pitched roof"},
        )
    )
    names = {(a.subject, a.name, a.source.value) for a in _run(install).assumptions}
    assert ("a0", "tilt", "estimated") in names
    assert ("a0", "system loss", "assumed") in names
    assert ("site", "albedo", "assumed") in names
    assert not any(name[1] == "capacity" for name in names)


def test_stored_record_adapter_requires_a_well_formed_record() -> None:
    with pytest.raises(ValueError):
        weather_from_record(
            {
                "source": {"provider": "p", "model": "m"},
                "retrievedAt": "2026-06-21T00:00:00",
                "hourly": [],
            }
        )
    with pytest.raises(ValueError):
        weather_from_record(
            {
                "source": {"provider": "p", "model": "m"},
                "retrievedAt": "2026-06-21T00:00:00+00:00",
                "hourly": [1],
            }
        )
    record = weather_from_record(
        {
            "source": {"provider": "p", "model": "m"},
            "retrievedAt": "2026-06-21T02:00:00+02:00",
            "hourly": [
                {
                    "validAt": "2026-06-21T03:00:00+02:00",
                    "temperatureC": 12,
                    "windSpeedKmh": 36,
                }
            ],
        }
    )
    hour = record.hours[0]
    assert hour.valid_at == datetime(2026, 6, 21, 1, tzinfo=UTC)
    assert hour.wind_speed_ms == pytest.approx(10.0)
    assert hour.ghi_w_m2 is None  # an older snapshot without irradiance
    assert record.retrieved_at == datetime(2026, 6, 21, 0, tzinfo=UTC)
