"""Read one weather forecast from Open-Meteo's KNMI Netherlands model."""

import json
from datetime import UTC, datetime, timedelta
from http.client import HTTPException, HTTPMessage
from math import isfinite
from types import MappingProxyType
from typing import IO
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from habiwise.home import Coordinates
from habiwise.weather import (
    Aggregation,
    CurrentConditions,
    HourlyForecast,
    WeatherForecast,
    WeatherVariable,
)

PROVIDER = "Open-Meteo"
MODEL = "knmi_harmonie_arome_netherlands"
MODEL_NAME = "KNMI HARMONIE AROME Netherlands"

_ENDPOINT = "https://api.open-meteo.com/v1/forecast"
_TIMEOUT = 5
_MAX_BYTES = 256 * 1024
_HOURS = 48
_PAST_HOURS = 26
"""Earlier hours in the same request: a local day is at most 25 hours long, so
the elapsed part of today is always covered (no extra request)."""
_HOUR = timedelta(hours=1)
_CURRENT_INTERVAL = 900
_MAX_CURRENT_AGE = timedelta(minutes=30)
_BASELINE = {
    "temperature_2m": WeatherVariable.TEMPERATURE,
    "relative_humidity_2m": WeatherVariable.RELATIVE_HUMIDITY,
    "apparent_temperature": WeatherVariable.APPARENT_TEMPERATURE,
    "precipitation": WeatherVariable.PRECIPITATION,
    "wind_speed_10m": WeatherVariable.WIND_SPEED,
    "wind_direction_10m": WeatherVariable.WIND_DIRECTION,
    "wind_gusts_10m": WeatherVariable.WIND_GUST,
    "cloud_cover": WeatherVariable.CLOUD_COVER,
    "weather_code": WeatherVariable.WEATHER_CODE,
}
_HOURLY = _BASELINE | {
    "dew_point_2m": WeatherVariable.DEW_POINT,
    "pressure_msl": WeatherVariable.PRESSURE_MSL,
    "surface_pressure": WeatherVariable.SURFACE_PRESSURE,
    "cloud_cover_low": WeatherVariable.LOW_CLOUD_COVER,
    "cloud_cover_mid": WeatherVariable.MID_CLOUD_COVER,
    "cloud_cover_high": WeatherVariable.HIGH_CLOUD_COVER,
    "shortwave_radiation": WeatherVariable.GLOBAL_IRRADIANCE,
    "direct_normal_irradiance": WeatherVariable.DIRECT_NORMAL_IRRADIANCE,
    "diffuse_radiation": WeatherVariable.DIFFUSE_IRRADIANCE,
}


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(
        self,
        req: Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> None:
        # Keep household coordinates on the configured HTTPS endpoint.
        return None


_OPENER = build_opener(_NoRedirects())


class WeatherProviderError(ValueError):
    """Open-Meteo could not return a usable forecast."""


def fetch_forecast(coordinates: Coordinates) -> WeatherForecast:
    """Fetch current estimates and the next 48 hourly valid times in UTC."""
    coordinates = Coordinates.parse(coordinates.latitude, coordinates.longitude)
    query = urlencode(
        {
            "latitude": coordinates.latitude,
            "longitude": coordinates.longitude,
            "models": MODEL,
            "forecast_hours": _HOURS + 1,
            "past_hours": _PAST_HOURS,
            "timezone": "GMT",
            "timeformat": "unixtime",
            "wind_speed_unit": "kmh",
            "temperature_unit": "celsius",
            "precipitation_unit": "mm",
            "current": ",".join(_BASELINE),
            "hourly": ",".join(_HOURLY),
        }
    )
    request = Request(f"{_ENDPOINT}?{query}", headers={"Accept": "application/json"})
    try:
        with _OPENER.open(request, timeout=_TIMEOUT) as response:
            body = response.read(_MAX_BYTES + 1)
    except HTTPError as error:
        error.close()
        if error.code == 400:
            raise WeatherProviderError(
                "Open-Meteo rejected the request. Check that the home is within the KNMI model area."
            ) from None
        if error.code == 429:
            raise WeatherProviderError("Open-Meteo's rate limit was reached.") from None
        raise WeatherProviderError("Open-Meteo is unavailable.") from None
    except (OSError, HTTPException):
        raise WeatherProviderError("Open-Meteo is unavailable.") from None

    retrieved_at = datetime.now(UTC)
    try:
        if len(body) > _MAX_BYTES:
            raise ValueError
        document = _object(json.loads(body))
        if (
            type(document.get("utc_offset_seconds")) is not int
            or document["utc_offset_seconds"] != 0
        ):
            raise ValueError
        grid = Coordinates.parse(document["latitude"], document["longitude"])
        current = _current(document)
        earlier, hourly = _hourly(document, current.valid_at)
    except (KeyError, ValueError, TypeError, RecursionError, OverflowError, OSError):
        raise WeatherProviderError(
            "Open-Meteo returned an invalid or incomplete forecast."
        ) from None

    if hourly[-1].valid_at <= retrieved_at:
        raise WeatherProviderError("The Open-Meteo forecast window has expired.")
    age = retrieved_at - current.valid_at
    if age < timedelta(0):
        raise WeatherProviderError(
            "Open-Meteo's current conditions are dated in the future."
        )
    if age > _MAX_CURRENT_AGE:
        raise WeatherProviderError("Open-Meteo's current conditions are too old.")

    return WeatherForecast(
        PROVIDER,
        MODEL,
        coordinates,
        grid,
        retrieved_at,
        current,
        hourly,
        earlier=earlier,
    )


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError
    return value


def _timestamp(value: object, step: int) -> datetime:
    if type(value) is not int or value % step:
        raise ValueError
    return datetime.fromtimestamp(value, tz=UTC)


def _measurement(value: object, variable: WeatherVariable) -> int | float | None:
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not isfinite(value)
    ):
        raise ValueError
    if variable is WeatherVariable.WEATHER_CODE and not isinstance(value, int):
        raise ValueError
    return value


def _check_unit(unit: object, variable: WeatherVariable, *, has_values: bool) -> None:
    if unit == variable.unit:
        return
    if has_values or unit not in (None, "undefined"):
        raise ValueError


def _current(document: dict[str, object]) -> CurrentConditions:
    current = _object(document["current"])
    units = _object(document["current_units"])
    if (
        units["time"] != "unixtime"
        or units["interval"] != "seconds"
        or type(current["interval"]) is not int
        or current["interval"] != _CURRENT_INTERVAL
    ):
        raise ValueError
    valid_at = _timestamp(current["time"], _CURRENT_INTERVAL)
    values = {}
    for key, variable in _BASELINE.items():
        value = _measurement(current.get(key), variable)
        _check_unit(units.get(key), variable, has_values=value is not None)
        values[variable] = value
    return CurrentConditions(
        valid_at,
        timedelta(seconds=_CURRENT_INTERVAL),
        MappingProxyType(values),
        Aggregation.INTERPOLATED_HOURLY_MAX,
    )


def _hourly(
    document: dict[str, object], current_at: datetime
) -> tuple[tuple[HourlyForecast, ...], tuple[HourlyForecast, ...]]:
    hourly = _object(document["hourly"])
    units = _object(document["hourly_units"])
    times = hourly["time"]
    if (
        units["time"] != "unixtime"
        or not isinstance(times, list)
        or len(times) != _PAST_HOURS + _HOURS + 1
    ):
        raise ValueError
    timestamps = [_timestamp(value, 3600) for value in times]
    first_hour = current_at.replace(minute=0, second=0, microsecond=0)
    if any(
        timestamp != first_hour + (index - _PAST_HOURS) * _HOUR
        for index, timestamp in enumerate(timestamps)
    ):
        raise ValueError

    rows: list[dict[WeatherVariable, int | float | None]] = [{} for _ in timestamps]
    for key, variable in _HOURLY.items():
        column = hourly.get(key, [None] * len(timestamps))
        if not isinstance(column, list) or len(column) != len(timestamps):
            raise ValueError
        values = [_measurement(value, variable) for value in column]
        _check_unit(
            units.get(key),
            variable,
            has_values=any(value is not None for value in values),
        )
        for row, value in zip(rows, values, strict=True):
            row[variable] = value

    # The current hour and the earlier hours precede the future window.
    samples = tuple(
        HourlyForecast(timestamp, _HOUR, MappingProxyType(row))
        for timestamp, row in zip(timestamps, rows, strict=True)
    )
    split = _PAST_HOURS + 1
    return samples[:split], samples[split:]
