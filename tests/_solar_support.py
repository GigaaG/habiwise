"""Fictional installation, sky and cache fixtures for the solar forecast tests."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType

from habiwise import solar_model as model
from habiwise.home import Coordinates
from habiwise.morning_studio import main as refresh_main
from habiwise.solar_geometry import SolarGeometry
from habiwise.weather import (
    Aggregation,
    CurrentConditions,
    HourlyForecast,
    WeatherForecast,
    WeatherVariable,
)

LATITUDE, LONGITUDE = 52.1, 5.2
SYDNEY = Coordinates(-33.87, 151.21)
# Half an hour after local midnight in Amsterdam: the 48 stored hours then cover
# all of today and tomorrow.
JUNE = datetime(2026, 6, 20, 22, 30, tzinfo=UTC)
DECEMBER = datetime(2026, 12, 17, 23, 30, tzinfo=UTC)

type Sky = Callable[[datetime, SolarGeometry], tuple[float, float, float]]


def clear(share: float = 1.0) -> Sky:
    """Hour-mean (GHI, DNI, DHI) from the clear-sky model, scaled by `share`."""

    def sky(end: datetime, geometry: SolarGeometry) -> tuple[float, float, float]:
        totals = [0.0, 0.0, 0.0]
        for minute in range(5, 60, 10):
            instant = end - timedelta(minutes=60 - minute)
            position = geometry.position_at(instant)
            if position.elevation_deg <= 0:
                continue
            values = model.clear_sky(
                90 - position.elevation_deg,
                0.0,
                3.0,
                model.extraterrestrial_irradiance(instant.timetuple().tm_yday),
            )
            for index, value in enumerate((values.ghi, values.dni, values.dhi)):
                totals[index] += value / 6 * share
        return totals[0], totals[1], totals[2]

    return sky


def forecast(
    retrieved_at: datetime,
    geometry: SolarGeometry,
    sky: Sky,
    *,
    hours: int = 48,
    temperature: float | None = 15.0,
    wind_kmh: float = 7.2,
    earlier_hours: int = 0,
) -> WeatherForecast:
    first = retrieved_at.replace(minute=0, second=0, microsecond=0)
    hourly: list[HourlyForecast] = []
    earlier: list[HourlyForecast] = []
    for index in range(1 - earlier_hours, hours + 1):
        end = first + timedelta(hours=index)
        ghi, dni, dhi = sky(end, geometry)
        (earlier if index <= 0 else hourly).append(
            HourlyForecast(
                end,
                timedelta(hours=1),
                MappingProxyType(
                    {
                        WeatherVariable.TEMPERATURE: temperature,
                        WeatherVariable.WIND_SPEED: wind_kmh,
                        WeatherVariable.GLOBAL_IRRADIANCE: ghi,
                        WeatherVariable.DIRECT_NORMAL_IRRADIANCE: dni,
                        WeatherVariable.DIFFUSE_IRRADIANCE: dhi,
                    }
                ),
            )
        )
    current = CurrentConditions(
        first,
        timedelta(minutes=15),
        MappingProxyType({WeatherVariable.TEMPERATURE: temperature}),
        Aggregation.INTERPOLATED_HOURLY_MAX,
    )
    grid = Coordinates(LATITUDE, LONGITUDE)
    return WeatherForecast(
        "Open-Meteo",
        "knmi_harmonie_arome_netherlands",
        grid,
        grid,
        retrieved_at,
        current,
        tuple(hourly),
        earlier=tuple(earlier),
    )


def household(tmp_path: Path) -> Path:
    config = tmp_path / "household.local.toml"
    config.write_text(
        '[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n'
        f"[home.coordinates]\nlatitude = {LATITUDE}\nlongitude = {LONGITUDE}\n",
        encoding="utf-8",
    )
    return config


def store_weather(config: Path, directory: Path, weather: WeatherForecast) -> None:
    """Store a forecast exactly as `morning_studio --refresh` would."""
    status = refresh_main(
        [str(config), "--refresh", "--output-dir", str(directory)],
        clock=lambda: weather.retrieved_at,
        fetch=lambda _: weather,
    )
    assert status == 0
