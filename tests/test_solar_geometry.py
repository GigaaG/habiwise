import socket
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from habiwise.home import Coordinates, DutchAddress, ResolvedAddress
from habiwise.home_cache import save_resolution
from habiwise.solar_geometry import SolarGeometry, main

MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)


def test_reference_position() -> None:
    # Reda and Andreas, NREL/TP-560-34302, Appendix A (unrefracted e0 and Phi).
    site = SolarGeometry(Coordinates(39.742476, -105.1786), ZoneInfo("UTC"))
    instant = datetime(2003, 10, 17, 12, 30, 30, tzinfo=timezone(-7 * HOUR))
    position = site.position_at(instant)
    assert position.elevation_deg == pytest.approx(39.872046, abs=0.05)
    assert position.azimuth_deg == pytest.approx(194.340241, abs=0.05)
    assert site.position_at(instant.astimezone(UTC)) == position


@pytest.mark.parametrize(
    ("latitude", "longitude", "rise", "setting"),
    [
        (-35, 0, "1996-07-05T07:08:15+00:00", "1996-07-05T17:01:04+00:00"),
        (39, -105, "2015-01-02T07:19:00-07:00", "2015-01-02T16:49:00-07:00"),
    ],
)
def test_reference_day(
    latitude: float, longitude: float, rise: str, setting: str
) -> None:
    # Independent NREL SPA southern fixture and USNO northern table in pvlib.
    sunrise = datetime.fromisoformat(rise)
    sunset = datetime.fromisoformat(setting)
    site = SolarGeometry(Coordinates(latitude, longitude), ZoneInfo("UTC"))
    day = site.daily(sunrise.date())
    assert day.sunrise is not None
    assert day.sunset is not None
    assert abs(day.sunrise - sunrise) < 2 * MINUTE
    assert abs(day.sunset - sunset) < 2 * MINUTE


@pytest.mark.parametrize(("latitude", "summer_month"), [(52.3, 6), (-52.3, 12)])
def test_seasons_and_daylight_change(latitude: float, summer_month: int) -> None:
    site = SolarGeometry(Coordinates(latitude, 5.1), ZoneInfo("UTC"))
    summer = site.daily(date(2026, summer_month, 21))
    winter = site.daily(date(2026, 18 - summer_month, 21))
    assert summer.daylight_duration - winter.daylight_duration > 8 * HOUR
    day = site.daily(date(2026, 3, 20))
    previous = site.daily(date(2026, 3, 19))
    assert day.daylight_change == day.daylight_duration - previous.daylight_duration
    assert (day.daylight_change > timedelta(0)) == (latitude > 0)


def test_twilight_and_light_band_directions() -> None:
    site = SolarGeometry(Coordinates(52.3, 5.1), ZoneInfo("Europe/Amsterdam"))
    day = site.daily(date(2026, 3, 20))
    for band, lower, upper in (
        (day.civil_twilight, -6, -0.833),
        (day.nautical_twilight, -12, -6),
        (day.astronomical_twilight, -18, -12),
        (day.golden_hour, -4, 6),
        (day.blue_hour, -6, -4),
    ):
        (morning,) = band.morning
        (evening,) = band.evening
        for instant, elevation in (
            (morning.start, lower),
            (morning.end, upper),
            (evening.start, upper),
            (evening.end, lower),
        ):
            assert site.position_at(instant).elevation_deg == pytest.approx(
                elevation, abs=0.01
            )
    assert day.solar_noon is not None
    assert 170 < site.position_at(day.solar_noon).azimuth_deg < 190
    assert day.sunrise is not None and day.sunset is not None
    assert 0 < site.position_at(day.sunrise).azimuth_deg < 180
    assert 180 < site.position_at(day.sunset).azimuth_deg < 360


@pytest.mark.parametrize(
    ("month", "day_of_month", "hours"), [(3, 29, 23), (10, 25, 25)]
)
def test_dst_sampling_and_elapsed_daylight(
    month: int, day_of_month: int, hours: int
) -> None:
    zone = ZoneInfo("Europe/Amsterdam")
    # Use a polar day with the caller's chosen calendar rather than the site's zone.
    site = SolarGeometry(Coordinates(89.9 if month == 3 else -89.9, 180), zone)
    local_date = date(2026, month, day_of_month)
    path = site.path(local_date, HOUR)
    assert path == site.path(local_date, HOUR)
    assert len(path) == hours
    start = path[0].instant.astimezone(UTC)
    assert [sample.instant.astimezone(UTC) for sample in path] == [
        start + step * HOUR for step in range(hours)
    ]
    assert [sample.instant.fold for sample in path].count(1) == (
        1 if hours == 25 else 0
    )
    day = site.daily(local_date)
    assert day.sunrise is None and day.sunset is None
    assert day.daylight_duration == hours * HOUR
    remaining = site.remaining_daylight(path[4].instant)
    assert remaining.remaining_daylight == (hours - 4) * HOUR
    assert remaining.time_until_sunset is None


def test_polar_night_and_missing_twilight_crossing() -> None:
    site = SolarGeometry(Coordinates(70, 19), ZoneInfo("UTC"))
    night = site.daily(date(2026, 12, 21))
    assert night.daylight_duration == timedelta(0)
    assert night.sunrise is None and night.sunset is None
    assert night.civil_twilight.morning and night.civil_twilight.evening
    (morning,) = night.golden_hour.morning
    (evening,) = night.golden_hour.evening
    assert morning.end == evening.start
    bright = site.daily(date(2026, 5, 1))
    assert bright.sunrise is not None and bright.sunset is not None
    assert bright.civil_twilight.morning and bright.civil_twilight.evening
    assert not bright.nautical_twilight.morning and not bright.nautical_twilight.evening


def test_short_daylight_interval_between_hourly_samples() -> None:
    site = SolarGeometry(Coordinates(67.395, 5), ZoneInfo("UTC"))
    day = site.daily(date(2026, 12, 21))
    assert day.sunrise is not None and day.sunset is not None
    assert day.sunrise.hour == day.sunset.hour == 11
    assert timedelta(0) < day.daylight_duration < 10 * MINUTE
    assert site.remaining_daylight(day.sunset + MINUTE).remaining_daylight == timedelta(
        0
    )


def test_day_with_only_one_horizon_crossing() -> None:
    site = SolarGeometry(Coordinates(69, 0), ZoneInfo("UTC"))
    day = site.daily(date(2026, 5, 21))
    (daylight,) = day.daylight_intervals
    assert day.sunrise == daylight.start
    assert day.sunset is None
    assert daylight.end == datetime(2026, 5, 22, tzinfo=UTC)
    assert day.daylight_duration == daylight.duration


def test_daylight_can_span_both_local_day_boundaries() -> None:
    site = SolarGeometry(Coordinates(0, 180), ZoneInfo("UTC"))
    day = site.daily(date(2026, 3, 20))
    early, late = day.daylight_intervals
    assert early.start == datetime(2026, 3, 20, tzinfo=UTC)
    assert late.end == datetime(2026, 3, 21, tzinfo=UTC)
    assert early.end == day.sunset and late.start == day.sunrise
    assert day.solar_noon is not None
    remaining = site.remaining_daylight(early.start + HOUR)
    assert remaining.remaining_daylight == day.daylight_duration - HOUR
    assert remaining.time_until_sunset == early.duration - HOUR
    assert site.remaining_daylight(late.start).time_until_sunset is None


def test_skipped_date_and_midnight_gap() -> None:
    skipped = SolarGeometry(Coordinates(-13.8, -171.8), ZoneInfo("Pacific/Apia"))
    assert not skipped.path(date(2011, 12, 30), HOUR)
    assert skipped.daily(date(2011, 12, 30)).daylight_duration == timedelta(0)
    first, *_ = skipped.path(date(2011, 12, 31), HOUR)
    assert first.instant.date() == date(2011, 12, 31)
    gap = SolarGeometry(Coordinates(-23, -46), ZoneInfo("America/Sao_Paulo"))
    assert gap.path(date(2018, 11, 4), HOUR)[0].instant.hour == 1


def test_rejects_invalid_inputs() -> None:
    for coordinates in (Coordinates(float("nan"), 0), Coordinates(0, 181)):
        with pytest.raises(ValueError, match="finite number"):
            SolarGeometry(coordinates, ZoneInfo("UTC"))
    site = SolarGeometry(Coordinates(90, -180), ZoneInfo("UTC"))
    for calculate in (site.position_at, site.remaining_daylight):
        with pytest.raises(ValueError, match="timezone-aware"):
            calculate(datetime(2026, 3, 20))
    for interval in (timedelta(0), -MINUTE, timedelta(days=2)):
        with pytest.raises(ValueError, match="sampling interval"):
            site.path(date(2026, 3, 20), interval)
    position = site.position_at(datetime(2026, 3, 20, tzinfo=UTC))
    assert 0 <= position.azimuth_deg < 360
    assert -90 <= position.elevation_deg <= 90


def test_cli_home_profile_without_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def offline(*args: object, **kwargs: object) -> None:
        pytest.fail("Solar calculations must not use the network")

    monkeypatch.setattr(socket, "socket", offline)
    monkeypatch.setattr(socket, "getaddrinfo", offline)
    config = tmp_path / "household.local.toml"
    profile = """
[home]
country_code = "NL"
timezone = "Europe/Amsterdam"
[home.address]
postal_code = "1234 ZZ"
house_number = 98765
"""
    config.write_text(profile, encoding="utf-8")
    args = [str(config), "--instant", "2026-03-20T12:00:00+01:00"]
    assert main(args) == 2
    error = capsys.readouterr().err
    assert "coordinates" in error
    assert "1234" not in error and "98765" not in error and str(config) not in error

    save_resolution(
        config,
        DutchAddress.parse("1234 ZZ", 98765),
        ResolvedAddress(
            "test", datetime(2026, 3, 1, tzinfo=UTC), coordinates=Coordinates(52, 5)
        ),
    )
    assert main(args) == 0
    cached = capsys.readouterr().out
    assert "2026-03-20T12:00:00+01:00" in cached
    assert "Solar path" not in cached
    config.write_text(
        profile + "\n[home.coordinates]\nlatitude = 0\nlongitude = 180\n",
        encoding="utf-8",
    )
    assert main(args + ["--path-minutes", "720"]) == 0
    manual = capsys.readouterr().out
    assert "Solar path (2 samples)" in manual
    assert "Elevation -" in manual and "Elevation -" not in cached
    assert "1234" not in manual and "98765" not in manual
