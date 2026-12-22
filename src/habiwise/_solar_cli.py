"""Terminal report for the solar production forecast; makes no requests."""

import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from habiwise._cli import SafeArgumentParser
from habiwise.morning_studio import (
    DEFAULT_OUTPUT_DIR,
    IncompatibleSnapshot,
    load_home_forecast,
)
from habiwise.solar_forecast import (
    AvailabilityStatus,
    DayForecast,
    Freshness,
    IntervalForecast,
    IntervalState,
    SolarForecast,
    WeatherInput,
    forecast_solar,
    weather_from_record,
)
from habiwise.solar_geometry import SolarGeometry
from habiwise.solar_installation import SolarInstallation, load_installation
from habiwise.startup import ConfigurationError, load_home_profile

_UNAVAILABLE = {
    "installation-missing": "no solar installation is configured (use --solar)",
    "not-refreshed": "no weather forecast is stored yet",
    "home-changed": "the stored weather belongs to another home",
    "missing-coordinates": "the home has no coordinates",
    "missing-home": "no [home] profile is configured",
    "simulated": "the stored forecast is simulated",
    "weather-expired": "the stored weather forecast has expired",
    "weather-without-irradiance": (
        "the stored weather has no solar irradiance (refresh it with morning_studio)"
    ),
}


def main(
    argv: list[str] | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    parser = SafeArgumentParser(
        description="Forecast gross photovoltaic production from stored weather."
    )
    parser.add_argument("config", type=Path, help="Local household TOML configuration")
    parser.add_argument("--solar", type=Path, help="Local solar installation TOML")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Morning Studio data directory holding the stored weather",
    )
    parser.add_argument("--hourly", action="store_true", help="Show every hour")
    args = parser.parse_args(argv)
    now = clock()
    try:
        profile = load_home_profile(args.config)
        if profile is None or profile.coordinates is None:
            raise ConfigurationError(
                "Solar forecasts require manual home coordinates or a cached address resolution."
            )
        installation = load_installation(args.solar) if args.solar else None
        record, missing = load_home_forecast(args.output_dir, profile, now)
        weather = weather_from_record(record) if record else None
    except ConfigurationError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2
    except (IncompatibleSnapshot, ValueError, KeyError):
        print(
            "The stored snapshot is unreadable or from another version. "
            "It was left unchanged.",
            file=sys.stderr,
        )
        return 2
    geometry = SolarGeometry(profile.coordinates, profile.timezone)
    forecast = forecast_solar(
        installation, geometry, weather, now, missing=missing or "not-refreshed"
    )
    _print(forecast, installation, weather, args.hourly)
    return 1 if forecast.availability.status is AvailabilityStatus.UNAVAILABLE else 0


def _print(
    forecast: SolarForecast,
    installation: SolarInstallation | None,
    weather: WeatherInput | None,
    hourly: bool,
) -> None:
    print("Solar forecast · modelled gross PV production, not measured output")
    if installation is not None:
        print(
            f"Installation: {len(installation.arrays)} array(s), "
            f"{installation.capacity_wp / 1000:.2f} kWp DC · "
            f"{len(installation.inverters)} inverter(s), "
            f"{installation.ac_rating_w / 1000:.2f} kW AC · "
            f"configuration {forecast.installation_fingerprint}"
            + (
                f" (revision {forecast.installation_revision})"
                if forecast.installation_revision is not None
                else ""
            )
        )
    source = forecast.weather
    if source is not None:
        print(
            f"Weather: {source.provider} · {source.model} · retrieved "
            f"{_time(source.retrieved_at, forecast)} · {source.freshness.value}"
        )
        print(
            "Weather data by Open-Meteo (https://open-meteo.com/) using KNMI model "
            "data, CC BY 4.0. The provider does not supply the model run time."
        )
        if source.freshness is Freshness.STALE:
            print("WARNING: the stored weather is stale; values may be out of date.")
    availability = forecast.availability
    detail = (
        f": {_UNAVAILABLE.get(availability.reason, availability.reason)}"
        if availability.reason
        else ""
    )
    print(f"Status: {availability.status.value}{detail}")
    if forecast.days:
        print(
            "Weather forecast resolution: 1 hour (means over the preceding hour). "
            "Peaks are hourly means."
        )
    for label, day in zip(("Today", "Tomorrow"), forecast.days, strict=False):
        _print_day(label, day, forecast)
    if forecast.assumptions:
        print("\nAssumptions (not confirmed by you):")
        for item in forecast.assumptions:
            value = f"{item.value:g}" if isinstance(item.value, float) else item.value
            unit = item.unit if item.unit == "°" else f" {item.unit}".rstrip()
            basis = f" ({item.basis})" if item.basis else ""
            print(
                f"  {item.subject} · {item.name}: {value}{unit} "
                f"[{item.source.value}]{basis}"
            )
    if hourly and forecast.intervals:
        _print_hours(forecast)
    print(
        "\nLimits: gross production before local shading, snow, dirt and "
        "curtailment; not household surplus. Accuracy has not been validated "
        "against measured production."
    )


def _print_day(label: str, day: DayForecast, forecast: SolarForecast) -> None:
    if day.complete:
        note = "forecast covers every daylight hour"
    elif day.covered_energy_wh is None:
        note = "no daylight hour has forecast data"
    else:
        note = (
            f"partial coverage: {day.unknown_intervals} daylight hour(s) "
            "without forecast data"
        )
    print(f"\n{label} {day.local_date} · {note}")
    if day.full_day_energy_wh is not None:
        print(f"  Full-day estimate: {_kwh(day.full_day_energy_wh)}")
    elif day.covered_energy_wh is not None:
        print(
            "  Full-day estimate: unavailable. Covered hours only: "
            f"{_kwh(day.covered_energy_wh)} (not a bound on the day's output)"
        )
    else:
        print("  Full-day estimate: unavailable")
    if label == "Today":
        if day.remaining_energy_wh is None:
            print("  Estimate from now: unavailable")
        else:
            suffix = "" if day.remaining_complete else " (some later hours unknown)"
            print(
                f"  Estimate from now to midnight: {_kwh(day.remaining_energy_wh)}{suffix}"
            )
    for name, peak in (("Next peak", day.remaining_peak), ("Peak", day.peak)):
        if peak is not None and (name == "Peak" or label == "Today"):
            print(
                f"  {name}: {_power(peak.ac_power_w)} AC ({'mean over the remaining part' if name == 'Next peak' else 'hourly mean'}), "
                f"{_time(peak.start, forecast)[11:16]}-{_time(peak.end, forecast)[11:16]}"
            )
    print(f"  Clear-sky reference: {_kwh(day.clear_sky_energy_wh)} (comparison only)")
    for array in day.arrays:
        if day.covered_energy_wh is None:
            print(
                f"    {array.array_id}: unavailable, clear-sky {_kwh(array.clear_sky_ac_energy_wh)}"
            )
        else:
            print(
                f"    {array.array_id}: {_kwh(array.ac_energy_wh)} "
                f"({'full day' if day.complete else 'covered hours'}), "
                f"clear-sky {_kwh(array.clear_sky_ac_energy_wh)}"
            )
    print("  Modelled, not measured: no measured production is available yet.")


def _print_hours(forecast: SolarForecast) -> None:
    print("\nHour (local) · state · AC W · DC W · clipped Wh · clear-sky AC W")
    for item in forecast.intervals:
        print(_hour_line(item, forecast))


def _hour_line(item: IntervalForecast, forecast: SolarForecast) -> str:
    elapsed = (
        " (elapsed forecast)"
        if item.end <= forecast.created_at and item.state is IntervalState.ESTIMATED
        else ""
    )
    head = f"{_time(item.start, forecast)} · {item.state.value}"
    if item.state is IntervalState.UNKNOWN:
        reason = item.unknown_reason.value if item.unknown_reason else ""
        return f"{head} ({reason}) · clear-sky {item.clear_sky.ac_power_w:.0f}"
    output = item.expected
    assert output is not None
    return (
        f"{head} · {output.ac_power_w:.0f} · {output.dc_power_w:.0f} · "
        f"{output.clipped_energy_wh:.0f} · {item.clear_sky.ac_power_w:.0f}{elapsed}"
    )


def _kwh(watt_hours: float) -> str:
    if watt_hours < 1000:
        return f"{watt_hours:.0f} Wh"
    return f"{watt_hours / 1000:.2f} kWh"


def _power(watts: float) -> str:
    if watts < 1000:
        return f"{watts:.0f} W"
    return f"{watts / 1000:.2f} kW"


def _time(instant: datetime, forecast: SolarForecast) -> str:
    return instant.astimezone(forecast.timezone).strftime("%Y-%m-%d %H:%M %z")
