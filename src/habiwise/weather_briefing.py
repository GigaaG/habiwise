"""Presentation-neutral weather summaries and advice for briefing clients.

A forecast becomes a plain record with English keys, ISO 8601 instants in the
home timezone and explicit units. The record is re-evaluated whenever a
snapshot is built, so its provenance and advice always describe the build
time, also when the forecast itself was stored hours earlier. Nothing here
performs I/O.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, tzinfo
from types import MappingProxyType

from habiwise.home import Coordinates
from habiwise.weather import (
    Aggregation,
    CurrentConditions,
    HourlyForecast,
    WeatherForecast,
    WeatherValues,
    WeatherVariable,
)

FRESH_FOR = timedelta(hours=2)
"""A stored forecast counts as real for this long after retrieval, then stale."""

RAIN_MM_PER_HOUR = 0.3
RAIN_HOURS = 10
CLOTHING_RAIN_HOURS = 3
FROST_HOURS = 12
OUTLOOK_HOURS = 12

_SIMULATED_SOURCE = {"provider": "habiwise.weather_briefing", "model": "demonstration"}
_OPEN_METEO_SOURCE = {
    "attribution": "Weather data by Open-Meteo using KNMI model data",
    "url": "https://open-meteo.com/",
    "license": "CC BY 4.0",
}
_FIELDS = {
    "temperatureC": WeatherVariable.TEMPERATURE,
    "apparentTemperatureC": WeatherVariable.APPARENT_TEMPERATURE,
    "relativeHumidityPercent": WeatherVariable.RELATIVE_HUMIDITY,
    "precipitationMm": WeatherVariable.PRECIPITATION,
    "windSpeedKmh": WeatherVariable.WIND_SPEED,
    "windDirectionDegrees": WeatherVariable.WIND_DIRECTION,
    "windGustKmh": WeatherVariable.WIND_GUST,
    "cloudCoverPercent": WeatherVariable.CLOUD_COVER,
    "weatherCode": WeatherVariable.WEATHER_CODE,
}
# Hourly means over the preceding hour; they feed the solar production forecast.
_IRRADIANCE_FIELDS = {
    "globalHorizontalIrradianceWm2": WeatherVariable.GLOBAL_IRRADIANCE,
    "directNormalIrradianceWm2": WeatherVariable.DIRECT_NORMAL_IRRADIANCE,
    "diffuseHorizontalIrradianceWm2": WeatherVariable.DIFFUSE_IRRADIANCE,
}
# Upper bounds in m/s of Beaufort forces 0 to 11 (WMO).
_BEAUFORT_LIMITS = (0.3, 1.6, 3.4, 5.5, 8.0, 10.8, 13.9, 17.2, 20.8, 24.5, 28.5, 32.7)

type Record = dict[str, object]


def beaufort(speed_kmh: float | None) -> int | None:
    """Convert a mean wind speed in km/h to the Beaufort force."""
    if speed_kmh is None:
        return None
    speed = speed_kmh / 3.6
    return next(
        (force for force, limit in enumerate(_BEAUFORT_LIMITS) if speed < limit), 12
    )


def condition(code: object, precipitation_mm: object = None) -> str | None:
    """A coarse sky condition from a WMO weather code; unknown codes give None."""
    if not isinstance(code, int) or isinstance(code, bool):
        return None
    rain = precipitation_mm if isinstance(precipitation_mm, (int, float)) else 0.0
    if code in (0, 1):
        return "clear"
    if code == 2:
        return "partly-cloudy"
    if code == 3:
        return "cloudy"
    if code in (45, 48):
        return "fog"
    if 71 <= code <= 77 or code in (85, 86):
        return "snow"
    if 51 <= code <= 67 or 80 <= code <= 82 or 95 <= code <= 99:
        heavy = code in (65, 67, 82) or code >= 95 or rain >= 4.0
        return "heavy-rain" if heavy else "rain"
    return None


def forecast_record(
    forecast: WeatherForecast, timezone: tzinfo, *, simulated: bool = False
) -> Record:
    """Keep the parts of a forecast that clients need, without any coordinates."""
    source = _SIMULATED_SOURCE if simulated else _OPEN_METEO_SOURCE
    return {
        "provenance": "simulated" if simulated else "real",
        "source": {"provider": forecast.provider, "model": forecast.model} | source,
        "retrievedAt": _instant(forecast.retrieved_at, timezone),
        "current": _values(
            forecast.current.valid_at, forecast.current.values, timezone
        ),
        "hourly": [
            _values(hour.valid_at, hour.values, timezone, _IRRADIANCE_FIELDS)
            for hour in forecast.hourly
        ],
        "earlier": [
            _values(hour.valid_at, hour.values, timezone, _IRRADIANCE_FIELDS)
            for hour in forecast.earlier
        ],
    }


def weather_block(
    record: Mapping[str, object] | None,
    now: datetime,
    *,
    missing: str = "not-refreshed",
    last_refresh: Mapping[str, object] | None = None,
) -> Record:
    """Describe the stored forecast as it applies at `now`.

    Real data older than `FRESH_FOR` is stale. A forecast without future hours
    is unavailable. Advice is given for real and simulated data only.
    """
    block: Record
    hourly = [] if record is None else _future(record["hourly"], now)
    if record is None:
        block = {"provenance": "unavailable", "reason": missing}
    elif not hourly:
        block = {
            "provenance": "unavailable",
            "reason": "expired",
            "retrievedAt": record["retrievedAt"],
        }
    else:
        provenance = str(record["provenance"])
        if provenance != "simulated":
            age = now - _parse(record["retrievedAt"])
            provenance = "real" if timedelta(0) <= age <= FRESH_FOR else "stale"
        current = _mapping(record["current"])
        current = dict(current) | {
            "windBeaufort": beaufort(_number(current, "windSpeedKmh"))
        }
        block = {
            "provenance": provenance,
            "source": record["source"],
            "retrievedAt": record["retrievedAt"],
            "freshUntil": (_parse(record["retrievedAt"]) + FRESH_FOR).isoformat(),
            "current": current,
            "outlook": _outlook(hourly, now),
            "hourly": hourly,
            "earlier": _earlier(record, now),
            "advice": [] if provenance == "stale" else advice(current, hourly, now),
        }
    if last_refresh is not None:
        block["lastRefresh"] = dict(last_refresh)
    return block


def advice(
    current: Mapping[str, object], hourly: Sequence[Mapping[str, object]], now: datetime
) -> list[Record]:
    """Practical advice that the deterministic model forecast supports."""
    items = (
        _clothing(current, hourly, now),
        _rain(current, hourly, now),
        _frost(hourly, now),
    )
    return [item for item in items if item is not None]


def demonstration_forecast(now: datetime) -> WeatherForecast:
    """A fixed, clearly simulated forecast: a frosty night, showers after 14:00 UTC."""
    first = now.replace(minute=0, second=0, microsecond=0)
    hours = []
    for index in range(1, 49):
        hour = (first.hour + index) % 24
        temperature = -2.0 + 7.0 * max(0, 1 - abs(hour - 13) / 8)
        rain = 1.2 if 14 <= hour <= 16 else 0.0
        hours.append(
            HourlyForecast(
                first + timedelta(hours=index),
                timedelta(hours=1),
                _demo_values(temperature, rain, 18.0 if rain else 10.0),
            )
        )
    current = CurrentConditions(
        first,
        timedelta(minutes=15),
        _demo_values(-1.0, 0.0, 12.0),
        Aggregation.INTERPOLATED_HOURLY_MAX,
    )
    origin = Coordinates(0.0, 0.0)
    return WeatherForecast(
        _SIMULATED_SOURCE["provider"],
        _SIMULATED_SOURCE["model"],
        origin,
        origin,
        now,
        current,
        tuple(hours),
    )


def _demo_values(temperature: float, rain: float, wind: float) -> WeatherValues:
    return MappingProxyType(
        {
            WeatherVariable.TEMPERATURE: round(temperature, 1),
            WeatherVariable.APPARENT_TEMPERATURE: round(temperature - 3.0, 1),
            WeatherVariable.RELATIVE_HUMIDITY: 85,
            WeatherVariable.PRECIPITATION: rain,
            WeatherVariable.WIND_SPEED: wind,
            WeatherVariable.WIND_DIRECTION: 225,
            WeatherVariable.WIND_GUST: wind * 1.8,
            WeatherVariable.CLOUD_COVER: 90 if rain else 40,
            WeatherVariable.WEATHER_CODE: 80 if rain else 2,
        }
    )


def _clothing(
    current: Mapping[str, object], hourly: Sequence[Mapping[str, object]], now: datetime
) -> Record | None:
    feels = _number(current, "apparentTemperatureC")
    if feels is None:
        return None
    wind = _int(current, "windBeaufort")
    level = (
        "arctic"
        if feels <= -5
        else "winter"
        if feels <= 2
        else "warm"
        if feels <= 8
        else "light"
        if feels <= 14
        else "none"
    )
    extras = []
    if feels <= 3:
        extras.append("gloves")
    if feels <= 0:
        extras.append("hat")
    if (wind is not None and wind >= 5) or feels <= -3:
        extras.append("scarf")
    if _wet_hours(hourly, now, CLOTHING_RAIN_HOURS):
        extras.append("waterproof")
    return {
        "id": "clothing",
        "kind": "clothing",
        "tone": "info",
        "certainty": "expected",
        "params": {
            "level": level,
            "extras": extras,
            "feelsLikeC": feels,
            "windBft": wind,
        },
        "reason": {"kind": "feels-like", "params": {"feelsLikeC": feels}},
    }


def _rain(
    current: Mapping[str, object], hourly: Sequence[Mapping[str, object]], now: datetime
) -> Record | None:
    wet = _wet_hours(hourly, now, RAIN_HOURS)
    if not wet:
        return None
    wind = _int(current, "windBeaufort")
    windy = wind is not None and wind >= 6
    # Hourly precipitation is the sum over the hour that ends at validAt.
    first = _parse(wet[0]["validAt"])
    start = max(first - timedelta(hours=1), now).astimezone(first.tzinfo)
    return {
        "id": "rain",
        "kind": "raincoat" if windy else "umbrella",
        "tone": "caution",
        "certainty": "expected",
        "params": {
            "from": start.isoformat(),
            "until": wet[-1]["validAt"],
            "maxMm": max(_number(hour, "precipitationMm") or 0.0 for hour in wet),
            "windBft": wind,
        },
        "reason": {
            "kind": "wind-and-rain" if windy else "rain-expected",
            "params": {"probability": "unavailable"},
        },
    }


def _frost(hourly: Sequence[Mapping[str, object]], now: datetime) -> Record | None:
    hours = [
        (temperature, hour["validAt"])
        for hour in _within(hourly, now, FROST_HOURS)
        if (temperature := _number(hour, "temperatureC")) is not None
    ]
    if not hours:
        return None
    coldest, at = min(hours, key=lambda item: item[0])
    if coldest > 0:
        return None
    return {
        "id": "frost",
        "kind": "frost",
        "tone": "caution",
        "certainty": "expected",
        "params": {
            "minC": coldest,
            "at": at,
            "surfaceTemperatureC": None,
            "slipperyRisk": "possible",
        },
        "reason": {"kind": "air-temperature", "params": {}},
    }


def _outlook(hourly: Sequence[Mapping[str, object]], now: datetime) -> Record:
    hours = _within(hourly, now, OUTLOOK_HOURS)
    temperatures = [
        value for hour in hours if (value := _number(hour, "temperatureC")) is not None
    ]
    rain = [
        value
        for hour in hours
        if (value := _number(hour, "precipitationMm")) is not None
    ]
    return {
        "hours": len(hours),
        "until": hours[-1]["validAt"] if hours else None,
        "minTemperatureC": min(temperatures, default=None),
        "maxTemperatureC": max(temperatures, default=None),
        "precipitationMm": round(sum(rain), 1) if rain else None,
    }


def _wet_hours(
    hourly: Sequence[Mapping[str, object]], now: datetime, hours: int
) -> list[Mapping[str, object]]:
    return [
        hour
        for hour in _within(hourly, now, hours)
        if (_number(hour, "precipitationMm") or 0.0) >= RAIN_MM_PER_HOUR
    ]


def _within(
    hourly: Sequence[Mapping[str, object]], now: datetime, hours: int
) -> list[Mapping[str, object]]:
    end = now + timedelta(hours=hours)
    return [hour for hour in hourly if now < _parse(hour["validAt"]) <= end]


EARLIER_KEPT = timedelta(hours=30)
"""Elapsed model hours are kept this long: enough for the whole local day."""


def _earlier(record: Mapping[str, object], now: datetime) -> list[Record]:
    """Earlier model hours of a stored forecast, including those that elapsed since.

    They are model estimates for hours that have passed, never measurements. The
    briefing does not use them; the solar production forecast does.
    """
    stored = record.get("earlier", [])
    hourly = record["hourly"]
    if not isinstance(stored, list) or not isinstance(hourly, list):
        raise ValueError("earlier hours must be a list")
    merged: dict[datetime, Record] = {}
    for hour in [
        *stored,
        *(h for h in hourly if _parse(_mapping(h)["validAt"]) <= now),
    ]:
        entry = dict(_mapping(hour))
        merged[_parse(entry["validAt"])] = entry
    return [
        merged[moment]
        for moment in sorted(merged)
        if now - EARLIER_KEPT < moment <= now
    ]


def _future(hourly: object, now: datetime) -> list[Record]:
    if not isinstance(hourly, list):
        raise ValueError("hourly must be a list")
    return [
        dict(_mapping(hour))
        for hour in hourly
        if _parse(_mapping(hour)["validAt"]) > now
    ]


def _values(
    valid_at: datetime,
    values: WeatherValues,
    timezone: tzinfo,
    extra: Mapping[str, WeatherVariable] = MappingProxyType({}),
) -> Record:
    record: Record = {"validAt": _instant(valid_at, timezone)} | {
        key: values.get(variable) for key, variable in {**_FIELDS, **extra}.items()
    }
    record["condition"] = condition(
        values.get(WeatherVariable.WEATHER_CODE),
        values.get(WeatherVariable.PRECIPITATION),
    )
    return record


def _instant(value: datetime, timezone: tzinfo) -> str:
    return value.astimezone(timezone).isoformat()


def _parse(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("instant must be a string")
    instant = datetime.fromisoformat(value)
    if instant.utcoffset() is None:
        raise ValueError("instant needs an offset")
    return instant


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError("expected an object")
    return value


def _number(values: Mapping[str, object], key: str) -> float | None:
    value = values.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{key} must be a number")
    return float(value)


def _int(values: Mapping[str, object], key: str) -> int | None:
    value = _number(values, key)
    return None if value is None else int(value)
