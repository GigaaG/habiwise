"""Show model-derived current conditions and forecasts for a configured household."""

import sys
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from habiwise._cli import SafeArgumentParser
from habiwise.open_meteo import MODEL_NAME, WeatherProviderError, fetch_forecast
from habiwise.startup import ConfigurationError, load_home_profile
from habiwise.weather import WeatherValues, WeatherVariable

_SUMMARY_FIELDS = (
    WeatherVariable.TEMPERATURE,
    WeatherVariable.PRECIPITATION,
    WeatherVariable.WIND_SPEED,
    WeatherVariable.WEATHER_CODE,
)


def main(argv: list[str] | None = None) -> int:
    parser = SafeArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="Local household TOML configuration")
    parser.add_argument(
        "--all-hours", action="store_true", help="Show all 48 forecast hours"
    )
    args = parser.parse_args(argv)
    try:
        profile = load_home_profile(args.config)
        if profile is None or profile.coordinates is None:
            raise ConfigurationError(
                "Weather requires manual home coordinates or a cached address resolution."
            )
        forecast = fetch_forecast(profile.coordinates)
    except ConfigurationError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2
    except WeatherProviderError as error:
        print(error, file=sys.stderr)
        return 1

    timezone = profile.timezone
    print(f"{forecast.provider} · {MODEL_NAME} ({forecast.model})")
    print(f"Retrieved {_local_time(forecast.retrieved_at, timezone)}")
    print("Weather data by Open-Meteo (https://open-meteo.com/) using KNMI model data.")
    print(
        "CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). Times shown in the home timezone."
    )
    current = forecast.current
    print(
        f"\nCurrent model-derived conditions · {_local_time(current.valid_at, timezone)}"
    )
    print(_summary(current.values, current.values, "15 min"))

    hours = forecast.hourly if args.all_hours else forecast.hourly[:6]
    print(f"\nHourly forecast · {len(hours)} of {len(forecast.hourly)} hours")
    for hour in hours:
        elapsed = " (elapsed)" if hour.valid_at < forecast.retrieved_at else ""
        print(
            f"{_local_time(hour.valid_at, timezone)}{elapsed}  {_summary(hour.values, _SUMMARY_FIELDS, '1 h')}"
        )
    return 0


def _local_time(instant: datetime, timezone: ZoneInfo) -> str:
    return instant.astimezone(timezone).strftime("%Y-%m-%d %H:%M %z")


def _summary(
    values: WeatherValues, fields: Iterable[WeatherVariable], interval: str
) -> str:
    parts = []
    for field in fields:
        value = values[field]
        if field is WeatherVariable.WEATHER_CODE and value is not None:
            parts.append(f"code {value}")
        else:
            label = (
                f"{field.label} ({interval})"
                if field is WeatherVariable.PRECIPITATION
                else field.label
            )
            formatted = "unavailable" if value is None else f"{value:g} {field.unit}"
            parts.append(f"{label} {formatted}")
    return " · ".join(parts)


if __name__ == "__main__":
    raise SystemExit(main())
