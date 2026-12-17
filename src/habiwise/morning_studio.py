"""Write a local data snapshot for the Morning Studio and other briefing clients.

By default the snapshot is built offline: today's solar day is calculated
locally and the weather comes from the previously stored snapshot. Only
`--refresh` contacts a provider, with one bounded Open-Meteo forecast request
at most every 15 minutes. The snapshot holds derived local times and model
values only, never coordinates or an address.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path

from habiwise._cli import SafeArgumentParser
from habiwise.energy_briefing import household_block
from habiwise.home import Coordinates, HomeProfile
from habiwise.open_meteo import WeatherProviderError, fetch_forecast
from habiwise.solar_geometry import SolarGeometry
from habiwise.startup import ConfigurationError, load_home_profile
from habiwise.weather import WeatherForecast
from habiwise.weather_briefing import (
    demonstration_forecast,
    forecast_record,
    weather_block,
)
from habiwise.zonneplan_cache import State, StateError, StateFile, state_file_path

SCHEMA = "habiwise.morning-studio.live"
VERSION = "0.1.0"
DEFAULT_OUTPUT_DIR = Path("prototypes/morning-studio/data")
SNAPSHOT_NAME = "live.local.json"
SCRIPT_NAME = "live.local.js"
HOME_NAME = "live.home.local.json"
"""Local only, never for clients: which home the stored forecast belongs to."""
MIN_REFRESH_INTERVAL = timedelta(minutes=15)
"""At most one forecast request per interval, whatever the previous outcome."""

type Fetch = Callable[[Coordinates], WeatherForecast]


class IncompatibleSnapshot(ValueError):
    """The stored snapshot cannot be read as this schema and version."""


def build_snapshot(
    config: Path,
    now: datetime,
    *,
    weather: Mapping[str, object] | None = None,
    last_refresh: Mapping[str, object] | None = None,
    missing: str | None = None,
    energy: State | None = None,
    energy_missing: str = "no-cache",
) -> dict[str, object]:
    """Describe the solar day, stored weather and cached prices at `now`."""
    profile = load_home_profile(config)
    snapshot: dict[str, object] = {
        "schema": SCHEMA,
        "version": VERSION,
        "generatedAt": now.astimezone(UTC).isoformat(),
    }
    if profile is None:
        snapshot["solar"] = {"provenance": "unavailable", "reason": "missing-home"}
    else:
        snapshot["timezone"] = profile.timezone.key
        snapshot["solar"] = _solar(profile, now)
    snapshot["weather"] = weather_block(
        weather,
        now,
        missing=missing or _missing_weather(profile),
        last_refresh=last_refresh,
    )
    timezone = profile.timezone if profile else UTC
    snapshot["household"] = household_block(
        energy, now, timezone, missing=energy_missing
    )
    return snapshot


def load_stored(
    path: Path, now: datetime
) -> tuple[dict[str, object] | None, dict[str, object] | None]:
    """Read the stored forecast record and last refresh attempt, if any.

    Raises `IncompatibleSnapshot` for a file of another schema or version, or
    one that cannot be read, so that it is never overwritten.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, None
    except (OSError, UnicodeDecodeError):
        raise IncompatibleSnapshot from None
    try:
        document = json.loads(text)
        if (
            not isinstance(document, dict)
            or document.get("schema") != SCHEMA
            or document.get("version") != VERSION
        ):
            raise IncompatibleSnapshot
        weather = document.get("weather")
        if not isinstance(weather, dict):
            raise IncompatibleSnapshot
        last = weather.get("lastRefresh")
        if last is not None:
            if not isinstance(last, dict):
                raise IncompatibleSnapshot
            _next_refresh(last)
        if "hourly" not in weather:
            return None, last
        record = {
            key: weather[key]
            for key in ("provenance", "source", "retrievedAt", "current", "hourly")
        }
        if record["provenance"] not in ("real", "stale", "simulated"):
            raise IncompatibleSnapshot
        if record["provenance"] == "stale":
            record["provenance"] = "real"
        # Re-evaluate once so a damaged record is rejected before any request.
        weather_block(record, now)
        return record, last
    except (ValueError, KeyError, TypeError, RecursionError):
        raise IncompatibleSnapshot from None


def write_snapshot(directory: Path, snapshot: Mapping[str, object]) -> None:
    """Write the JSON snapshot and its script wrapper for `file://` pages."""
    payload = json.dumps(snapshot, ensure_ascii=False, indent=2)
    directory.mkdir(parents=True, exist_ok=True)
    _replace(directory / SNAPSHOT_NAME, payload + "\n")
    _replace(directory / SCRIPT_NAME, f"window.HABIWISE_LIVE = {payload};\n")


def main(
    argv: list[str] | None = None,
    *,
    now: datetime | None = None,
    clock: Callable[[], datetime] | None = None,
    fetch: Fetch = fetch_forecast,
) -> int:
    parser = SafeArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="Local household TOML configuration")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--refresh",
        action="store_true",
        help="Request one Open-Meteo forecast (at most every 15 minutes)",
    )
    mode.add_argument(
        "--simulate",
        action="store_true",
        help="Use a labelled demonstration forecast instead of real weather",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory for live.local.json and live.local.js (default: %(default)s)",
    )
    parser.add_argument(
        "--zonneplan-cache",
        type=Path,
        default=None,
        help="Zonneplan cache to read, never refresh (default: as python -m "
        "habiwise.zonneplan)",
    )
    args = parser.parse_args(argv)
    if clock is None:
        clock = (lambda: now) if now else (lambda: datetime.now(UTC))
    started = clock()
    try:
        profile = load_home_profile(args.config)
        record, last_refresh = load_stored(args.output_dir / SNAPSHOT_NAME, started)
    except (ConfigurationError, ValueError) as error:
        if isinstance(error, IncompatibleSnapshot):
            print(
                "The stored snapshot is unreadable or from another version. "
                "It was left unchanged; move it aside or choose another --output-dir.",
                file=sys.stderr,
            )
        else:
            print(f"Configuration error: {error}", file=sys.stderr)
        return 2

    status = 0
    timezone: tzinfo = profile.timezone if profile else UTC
    home = _home_key(profile)
    missing = None
    fetched = False
    if (
        record is not None
        and record["provenance"] != "simulated"
        and (home is None or _stored_home(args.output_dir) != home)
    ):
        # Never present another home's forecast; the refresh cooldown still holds.
        record = None
        missing = "home-changed" if home else None
    if args.simulate:
        # The refresh cooldown is kept so that simulation never enables a request.
        record = forecast_record(
            demonstration_forecast(started), timezone, simulated=True
        )
    elif args.refresh:
        coordinates = profile.coordinates if profile else None
        if coordinates is None:
            print(
                "Configuration error: Weather requires manual home coordinates "
                "or a cached address resolution.",
                file=sys.stderr,
            )
            return 2
        allowed_at = _next_refresh(last_refresh)
        if allowed_at is not None and started < allowed_at:
            print(
                "Weather was requested less than 15 minutes ago; using the stored "
                f"forecast. Next request allowed after {_local(allowed_at, timezone)}."
            )
        else:
            last_refresh = {"attemptedAt": _local(started, timezone)}
            try:
                record = forecast_record(fetch(coordinates), timezone)
                last_refresh["result"] = "stored"
                fetched = True
                missing = None
            except WeatherProviderError as error:
                print(f"{error} The previous forecast was kept.", file=sys.stderr)
                last_refresh["result"] = "provider-error"
                status = 1

    energy, energy_missing = _energy(args.zonneplan_cache or state_file_path())
    # Evaluate after any request: the provider stamps its retrieval afterwards.
    snapshot = build_snapshot(
        args.config,
        clock(),
        weather=record,
        last_refresh=last_refresh,
        missing=missing,
        energy=energy,
        energy_missing=energy_missing,
    )
    try:
        write_snapshot(args.output_dir, snapshot)
        if fetched and home is not None:
            _replace(args.output_dir / HOME_NAME, json.dumps({"home": home}) + "\n")
    except OSError:
        print("Could not write the snapshot to the output directory.", file=sys.stderr)
        return 1
    weather = snapshot["weather"]
    household = snapshot["household"]
    assert isinstance(weather, dict) and isinstance(household, dict)
    print(
        "Morning Studio snapshot written "
        f"(weather: {weather['provenance']}, prices: {household['provenance']})."
    )
    print("Reload the studio to use it.")
    return status


def _energy(path: Path) -> tuple[State | None, str]:
    """Read the Zonneplan cache offline; problems make prices unavailable."""
    if not path.is_file():
        return None, "no-cache"
    try:
        return StateFile(path).load(), "no-cache"
    except StateError:
        return None, "cache-invalid"


def _solar(profile: HomeProfile, now: datetime) -> dict[str, object]:
    if profile.coordinates is None:
        return {"provenance": "unavailable", "reason": "missing-coordinates"}
    local_date = now.astimezone(profile.timezone).date()
    day = SolarGeometry.from_home(profile).daily(local_date)
    return {
        "provenance": "real",
        "source": "habiwise.solar_geometry",
        "date": local_date.isoformat(),
        "sunrise": day.sunrise.isoformat() if day.sunrise else None,
        "sunset": day.sunset.isoformat() if day.sunset else None,
        "solarNoon": day.solar_noon.isoformat() if day.solar_noon else None,
        "daylightSeconds": round(day.daylight_duration.total_seconds()),
        "daylightChangeSeconds": round(day.daylight_change.total_seconds()),
    }


def _home_key(profile: HomeProfile | None) -> str | None:
    coordinates = profile.coordinates if profile else None
    if coordinates is None:
        return None
    text = f"{coordinates.latitude!r},{coordinates.longitude!r}"
    return hashlib.sha256(text.encode()).hexdigest()


def _stored_home(directory: Path) -> str | None:
    try:
        document = json.loads((directory / HOME_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    home = document.get("home") if isinstance(document, dict) else None
    return home if isinstance(home, str) else None


def _missing_weather(profile: HomeProfile | None) -> str:
    if profile is None:
        return "missing-home"
    if profile.coordinates is None:
        return "missing-coordinates"
    return "not-refreshed"


def _next_refresh(last_refresh: Mapping[str, object] | None) -> datetime | None:
    attempted = last_refresh.get("attemptedAt") if last_refresh else None
    if attempted is None:
        return None
    if not isinstance(attempted, str):
        raise ValueError("attemptedAt must be a string")
    instant = datetime.fromisoformat(attempted)
    if instant.utcoffset() is None:
        raise ValueError("attemptedAt needs an offset")
    return instant + MIN_REFRESH_INTERVAL


def _local(instant: datetime, timezone: tzinfo) -> str:
    return instant.astimezone(timezone).isoformat()


def _replace(path: Path, text: str) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


if __name__ == "__main__":
    raise SystemExit(main())
