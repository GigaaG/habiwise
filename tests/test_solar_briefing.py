"""The `solarProduction` block of the Morning Studio snapshot."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from _solar_support import DECEMBER, JUNE, clear, forecast, household

from habiwise.morning_studio import main
from habiwise.solar_geometry import SolarGeometry
from habiwise.startup import load_home_profile
from habiwise.weather import WeatherForecast

ROOT_EXAMPLE = Path(__file__).parent.parent / "solar.example.toml"


def _geometry(config: Path) -> SolarGeometry:
    profile = load_home_profile(config)
    assert profile is not None and profile.coordinates is not None
    return SolarGeometry(profile.coordinates, profile.timezone)


def _snapshot(
    tmp_path: Path,
    weather: WeatherForecast,
    *flags: str,
    solar: bool = True,
    later: timedelta = timedelta(0),
) -> dict[str, Any]:
    config = household(tmp_path)
    directory = tmp_path / "data"
    arguments = [str(config), "--output-dir", str(directory), *flags]
    if solar:
        arguments += ["--solar", str(ROOT_EXAMPLE)]
    status = main(
        arguments,
        clock=lambda: weather.retrieved_at + later,
        fetch=lambda _: weather,
    )
    assert status == 0
    stored: dict[str, Any] = json.loads(
        (directory / "live.local.json").read_text(encoding="utf-8")
    )
    return stored


def _weather(tmp_path: Path, **options: int) -> WeatherForecast:
    config = household(tmp_path)
    return forecast(JUNE, _geometry(config), clear(0.5), **options)


def test_solar_block_carries_units_slices_and_sources(tmp_path: Path) -> None:
    snapshot = _snapshot(tmp_path, _weather(tmp_path), "--refresh")
    block = snapshot["solarProduction"]
    assert isinstance(block, dict)
    assert block["provenance"] == "real"
    assert block["kind"] == "modelled-gross-production"
    assert block["source"]["license"] == "CC BY 4.0"
    hours = block["hourly"]
    assert hours
    produced = [hour for hour in hours if hour["state"] == "estimated"]
    assert produced
    for hour in produced:
        assert len(hour["slicesWh"]) == 6
        assert abs(sum(hour["slicesWh"]) - hour["energyWh"]) < 0.1
        assert hour["clearSkyEnergyWh"] >= hour["energyWh"] - 0.1


def test_without_solar_option_the_block_says_not_configured(tmp_path: Path) -> None:
    snapshot = _snapshot(tmp_path, _weather(tmp_path), "--refresh", solar=False)
    assert snapshot["solarProduction"] == {
        "provenance": "unavailable",
        "reason": "not-configured",
    }


def test_solar_option_without_a_refresh_or_stored_weather_invents_nothing(
    tmp_path: Path,
) -> None:
    snapshot = _snapshot(tmp_path, _weather(tmp_path))
    block = snapshot["solarProduction"]
    assert isinstance(block, dict)
    assert block["provenance"] == "unavailable"
    assert "hourly" not in block


def test_stored_weather_is_reused_and_turns_stale_after_two_hours(
    tmp_path: Path,
) -> None:
    weather = _weather(tmp_path)
    _snapshot(tmp_path, weather, "--refresh")
    snapshot = _snapshot(tmp_path, weather, later=timedelta(minutes=150))
    block = snapshot["solarProduction"]
    assert isinstance(block, dict)
    assert block["provenance"] == "stale"


def test_earlier_hours_survive_rebuilds_and_complete_today(tmp_path: Path) -> None:
    """Elapsed hours come from the same request and stay for later rebuilds."""
    config = household(tmp_path)
    afternoon = datetime(2026, 6, 20, 13, 30, tzinfo=UTC)
    weather = forecast(afternoon, _geometry(config), clear(0.5), earlier_hours=26)
    first = _snapshot(tmp_path, weather, "--refresh")
    later = _snapshot(tmp_path, weather, later=timedelta(minutes=40))
    for snapshot in (first, later):
        block = snapshot["solarProduction"]
        assert isinstance(block, dict)
        today = block["days"][0]
        assert today["date"] == "2026-06-20"
        assert today["complete"] is True
        assert today["unknownHours"] == 0
    stored = later["weather"]
    assert isinstance(stored, dict)
    assert stored["earlier"]


def test_without_earlier_hours_the_elapsed_day_stays_unknown(tmp_path: Path) -> None:
    config = household(tmp_path)
    afternoon = datetime(2026, 6, 20, 13, 30, tzinfo=UTC)
    weather = forecast(afternoon, _geometry(config), clear(0.5))
    block = _snapshot(tmp_path, weather, "--refresh")["solarProduction"]
    assert isinstance(block, dict)
    today = block["days"][0]
    assert today["complete"] is False
    assert today["fullDayWh"] is None


def test_winter_snapshot_is_small_but_present(tmp_path: Path) -> None:
    config = household(tmp_path)
    weather = forecast(DECEMBER, _geometry(config), clear(0.1))
    block = _snapshot(tmp_path, weather, "--refresh")["solarProduction"]
    assert isinstance(block, dict)
    assert block["provenance"] == "real"


def test_a_clock_that_advances_during_the_request_leaves_fresh_weather_fresh(
    tmp_path: Path,
) -> None:
    """The provider stamps its retrieval after the command started."""
    config = household(tmp_path)
    weather = forecast(JUNE + timedelta(minutes=2), _geometry(config), clear(0.5))
    readings = iter([JUNE, JUNE + timedelta(minutes=3)])
    directory = tmp_path / "data"

    status = main(
        [
            str(config),
            "--refresh",
            "--output-dir",
            str(directory),
            "--solar",
            str(ROOT_EXAMPLE),
        ],
        clock=lambda: next(readings, JUNE + timedelta(minutes=3)),
        fetch=lambda _: weather,
    )

    assert status == 0
    snapshot = json.loads((directory / "live.local.json").read_text(encoding="utf-8"))
    assert snapshot["solarProduction"]["provenance"] == "real"
    assert snapshot["weather"]["provenance"] == "real"
