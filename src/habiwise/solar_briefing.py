"""The solar production block of the Morning Studio snapshot.

Python does all the physics (`solar_forecast`); this module only turns a
`SolarForecast` into a plain record with English keys, local ISO 8601 instants
and explicit units. The studio shows it and never calculates production. Each
hour carries its energy in six equal slices of ten minutes so the display can
total "from now" exactly; nothing here is measured production.
"""

from datetime import datetime, tzinfo

from habiwise.solar_forecast import (
    FRESH_FOR,
    AvailabilityStatus,
    DayForecast,
    Freshness,
    IntervalForecast,
    IntervalState,
    SolarForecast,
)

type Record = dict[str, object]

SOURCE = {
    "attribution": "Weather data by Open-Meteo using KNMI model data",
    "url": "https://open-meteo.com/",
    "license": "CC BY 4.0",
}


def not_configured() -> Record:
    return {"provenance": "unavailable", "reason": "not-configured"}


def unavailable(reason: str) -> Record:
    return {"provenance": "unavailable", "reason": reason}


def block(forecast: SolarForecast, timezone: tzinfo) -> Record:
    """Describe a forecast; unusable forecasts become an unavailable block."""
    reason = forecast.availability.reason
    weather = forecast.weather
    if (
        forecast.availability.status is AvailabilityStatus.UNAVAILABLE
        or weather is None
        or weather.freshness is Freshness.UNAVAILABLE
    ):
        return unavailable(reason or "not-refreshed")
    return {
        "provenance": "real" if weather.freshness is Freshness.FRESH else "stale",
        "kind": "modelled-gross-production",
        "source": {
            "provider": weather.provider,
            "model": weather.model,
            "method": forecast.method,
            "version": forecast.version,
        }
        | SOURCE,
        "retrievedAt": _instant(weather.retrieved_at, timezone),
        "freshUntil": _instant(weather.retrieved_at + FRESH_FOR, timezone),
        "capacityWp": forecast.capacity_wp,
        "acRatingW": forecast.ac_rating_w,
        "hourly": [_hour(item, timezone) for item in forecast.intervals],
        "days": [_day(day) for day in forecast.days],
    }


def _hour(item: IntervalForecast, timezone: tzinfo) -> Record:
    record: Record = {
        "start": _instant(item.start, timezone),
        "end": _instant(item.end, timezone),
        "state": item.state.value,
        "clearSkyPowerW": round(item.clear_sky.ac_power_w, 1),
        "clearSkyEnergyWh": round(item.clear_sky.ac_energy_wh, 1),
    }
    if item.state is IntervalState.UNKNOWN:
        record["reason"] = item.unknown_reason.value if item.unknown_reason else None
    if item.expected is not None:
        record["powerW"] = round(item.expected.ac_power_w, 1)
        record["energyWh"] = round(item.expected.ac_energy_wh, 1)
        record["slicesWh"] = [
            round(step.ac_power_w * step.hours, 2) for step in item.expected.sub_steps
        ]
    return record


def _day(day: DayForecast) -> Record:
    return {
        "date": day.local_date.isoformat(),
        "complete": day.complete,
        "unknownHours": day.unknown_intervals,
        "fullDayWh": _round(day.full_day_energy_wh),
        "coveredWh": _round(day.covered_energy_wh),
        "clearSkyWh": _round(day.clear_sky_energy_wh),
    }


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 1)


def _instant(value: datetime, timezone: tzinfo) -> str:
    return value.astimezone(timezone).isoformat()
