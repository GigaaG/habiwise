"""Write a local data snapshot for the Morning Studio and other briefing clients.

By default the snapshot is built offline: today's solar day is calculated
locally and the weather comes from the previously stored snapshot. Only
`--refresh` contacts a provider, with one bounded Open-Meteo forecast request
at most every 15 minutes, and `--refresh-commute` one bounded commute request set
(HERE route estimates and one NDW download, at most every 10 minutes) and
`--refresh-news` one request per enabled news feed (at most every 30 minutes
each) and `--refresh-waste` one HVC calendar request set (at most every 12 hours).
The snapshot holds derived local times and model values only, never coordinates or
an address.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo

from habiwise import (
    commute_briefing,
    day_context,
    here_routing,
    knmi_radar,
    local_credentials,
    network_briefing,
    news_briefing,
    pdok_brt,
    precipitation_briefing,
    solar_briefing,
    waste_briefing,
)
from habiwise._cli import SafeArgumentParser
from habiwise.commute import Commute, load_commute
from habiwise.energy_briefing import household_block
from habiwise.home import Coordinates, DutchAddress, HomeProfile
from habiwise.hvc import fetch_schedule
from habiwise.news import load_sources
from habiwise.open_meteo import WeatherProviderError, fetch_forecast
from habiwise.planning_settings import PlanningSettings, load_settings
from habiwise.solar_forecast import forecast_solar, weather_from_record
from habiwise.solar_geometry import SolarGeometry
from habiwise.solar_installation import SolarInstallation, load_installation
from habiwise.startup import ConfigurationError, load_home_profile
from habiwise.waste import WasteSchedule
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
RADAR_VIEW_NAME = "live.radar.local.json"
BASEMAP_DIR = "basemap"
"""Local only, never for clients: which household and settings the stored radar fits."""
HOME_NAME = "live.home.local.json"
"""Local only, never for clients: which home the stored forecast belongs to."""
MIN_REFRESH_INTERVAL = timedelta(minutes=15)
"""At most one forecast request per interval, whatever the previous outcome."""

type Fetch = Callable[[Coordinates], WeatherForecast]
DEFAULT_LATER_MINUTES = (30, 60)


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
    commute: Mapping[str, object] | None = None,
    commute_last_refresh: Mapping[str, object] | None = None,
    commute_missing: str = "not-configured",
    news: Sequence[Mapping[str, object]] = (),
    news_missing: str = "not-configured",
    radar: Mapping[str, object] | None = None,
    radar_last_refresh: Mapping[str, object] | None = None,
    radar_missing: str = "not-refreshed",
    solar_production: Mapping[str, object] | None = None,
    planning: PlanningSettings | None = None,
    routines: day_context.Routines = day_context.DEFAULT_ROUTINES,
    waste: Mapping[str, object] | None = None,
    waste_last_refresh: Mapping[str, object] | None = None,
    waste_missing: str = "not-configured",
    network: Mapping[str, object] | None = None,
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
    production = dict(solar_production or solar_briefing.not_configured())
    snapshot["household"] = household_block(
        energy,
        now,
        timezone,
        missing=energy_missing,
        production=production,
        settings=planning,
    )
    block = commute_briefing.evaluate(commute, now, missing=commute_missing)
    if commute_last_refresh is not None:
        block["lastRefresh"] = dict(commute_last_refresh)
    snapshot["commute"] = block
    news_block = news_briefing.build(news, now, missing=news_missing)
    if news:
        news_block["stored"] = list(news)
    snapshot["news"] = news_block
    precipitation_block = precipitation_briefing.evaluate(
        radar, now, timezone, missing=radar_missing
    )
    if radar_last_refresh is not None:
        precipitation_block["lastRefresh"] = dict(radar_last_refresh)
    snapshot["precipitation"] = precipitation_block
    snapshot["solarProduction"] = production
    if profile is not None and profile.country_code != "NL":
        # Only the Dutch calendar is built in; elsewhere the household lists its days off.
        routines = replace(routines, holidays=False)
    snapshot["context"] = day_context.build(now, timezone, routines)
    snapshot["waste"] = waste_briefing.build(
        waste, waste_last_refresh, now, timezone, routines, missing=waste_missing
    )
    if network is not None:
        snapshot["network"] = dict(network)
    return snapshot


def load_stored_news(path: Path) -> list[dict[str, object]]:
    """Read the stored per-source news records, if any; damage raises `IncompatibleSnapshot`."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        raise IncompatibleSnapshot from None
    block = document.get("news") if isinstance(document, dict) else None
    if block is None:
        return []
    try:
        return news_briefing.stored_records(block)
    except (ValueError, KeyError, TypeError):
        raise IncompatibleSnapshot from None


def load_stored_waste(
    path: Path,
) -> tuple[dict[str, object] | None, dict[str, object] | None]:
    """Read the stored waste calendar and its last request attempt, if any.

    A damaged block raises `IncompatibleSnapshot`. Expiry is judged by the caller.
    """
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, None
    except (OSError, ValueError):
        raise IncompatibleSnapshot from None
    block = document.get("waste") if isinstance(document, dict) else None
    if block is None:
        return None, None
    try:
        return waste_briefing.stored_record(block)
    except (ValueError, KeyError, TypeError):
        raise IncompatibleSnapshot from None


def load_stored_commute(
    path: Path,
) -> tuple[dict[str, object] | None, dict[str, object] | None]:
    """Read the stored commute block and its last request attempt, if any.

    A damaged block raises `IncompatibleSnapshot`. Expiry is judged by the caller.
    """
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, None
    except (OSError, ValueError):
        raise IncompatibleSnapshot from None
    block = document.get("commute") if isinstance(document, dict) else None
    if block is None:
        return None, None
    try:
        if not isinstance(block, dict):
            raise IncompatibleSnapshot
        last = block.get("lastRefresh")
        if last is not None:
            if not isinstance(last, dict):
                raise IncompatibleSnapshot
            _next_refresh(last, commute_briefing.MIN_REFRESH_INTERVAL)
        if block.get("provenance") not in ("real", "stale"):
            return None, last
        record = {
            key: value
            for key, value in block.items()
            if key not in ("provenance", "freshMinutes", "staleMinutes", "lastRefresh")
        }
        for key in ("retrievedAt", "journey", "advice"):
            if key not in record:
                raise IncompatibleSnapshot
        datetime.fromisoformat(record["retrievedAt"])
        return record, last
    except (ValueError, KeyError, TypeError):
        raise IncompatibleSnapshot from None


def load_stored_radar(
    path: Path,
) -> tuple[dict[str, object] | None, dict[str, object] | None]:
    """Read the stored precipitation record and its last request attempt, if any.

    A damaged block raises `IncompatibleSnapshot`. Expiry is judged by the caller.
    """
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, None
    except (OSError, ValueError):
        raise IncompatibleSnapshot from None
    block = document.get("precipitation") if isinstance(document, dict) else None
    if block is None:
        return None, None
    try:
        if not isinstance(block, dict):
            raise IncompatibleSnapshot
        last = block.get("lastRefresh")
        if last is not None:
            if not isinstance(last, dict):
                raise IncompatibleSnapshot
            _next_refresh(last, precipitation_briefing.MIN_REFRESH_INTERVAL)
        if block.get("provenance") not in ("real", "stale"):
            return None, last
        record = {
            key: value
            for key, value in block.items()
            if key
            not in ("provenance", "freshUntil", "validUntil", "advice", "lastRefresh")
        }
        precipitation_briefing.validate_record(record)
        return record, last
    except (ValueError, KeyError, TypeError):
        raise IncompatibleSnapshot from None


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
        if "earlier" in weather:
            record["earlier"] = weather["earlier"]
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
    opener: Callable[..., object] | None = None,
    ndw_opener: Callable[..., object] | None = None,
    news_opener: Callable[..., object] | None = None,
    radar_opener: Callable[..., object] | None = None,
    map_opener: Callable[..., object] | None = None,
    waste_fetch: Callable[[DutchAddress, date], WasteSchedule] = fetch_schedule,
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
    parser.add_argument(
        "--commute",
        type=Path,
        default=None,
        help="Private commute TOML file (see docs/commute.md); needed by "
        "--refresh-commute",
    )
    parser.add_argument(
        "--refresh-commute",
        action="store_true",
        help="Request the commute once: HERE route estimates (at most four) and "
        "one NDW download, at most every 10 minutes",
    )
    parser.add_argument(
        "--later",
        nargs="*",
        type=int,
        default=list(DEFAULT_LATER_MINUTES),
        metavar="MINUTES",
        help="with --refresh-commute: also estimate leaving this many minutes "
        "from now (default: 30 60)",
    )
    parser.add_argument(
        "--arrive-by",
        metavar="HH:MM",
        help="with --refresh-commute: latest desired arrival today, local time",
    )
    parser.add_argument(
        "--news",
        type=Path,
        default=None,
        help="Private news sources TOML file (see docs/news.md); needed by "
        "--refresh-news",
    )
    parser.add_argument(
        "--refresh-news",
        action="store_true",
        help="Request each enabled news feed once, at most every 30 minutes per feed",
    )
    parser.add_argument(
        "--radar",
        type=Path,
        default=None,
        help="Optional private radar TOML file: radius and place names (see "
        "docs/integrations/knmi-radar.md)",
    )
    parser.add_argument(
        "--solar",
        type=Path,
        default=None,
        help="Optional private solar installation TOML file (see "
        "docs/solar-forecast.md): adds the expected solar production, from the "
        "stored weather and without any request",
    )
    parser.add_argument(
        "--planning",
        type=Path,
        default=None,
        help="Optional private planning settings TOML file (see "
        "docs/morning-studio.md): base load, cooking, main fuse, feed-in rules "
        "and the appliances to plan; every value keeps its origin",
    )
    parser.add_argument(
        "--routines",
        type=Path,
        default=None,
        help="Optional private routines TOML file (see docs/morning-studio.md): "
        "workdays, the parts of the day and the window in which commute advice "
        "is relevant; without it, documented weekday defaults apply",
    )
    parser.add_argument(
        "--refresh-waste",
        action="store_true",
        help="Request the HVC waste collection calendar (address lookup, one or two "
        "calendar years and the stream names), at most every 12 hours; needs a Dutch "
        "home address. HVC's own conditions are unconfirmed (#29), see "
        "docs/integrations/hvc.md",
    )
    parser.add_argument(
        "--network-state",
        type=Path,
        default=None,
        help="Network health state file written by habiwise.network_check: adds a "
        "network block (only a lasting problem or a solved one becomes a card); "
        "nothing is measured here",
    )
    parser.add_argument(
        "--refresh-radar",
        action="store_true",
        help="Request the KNMI two-hour radar nowcast once (a file listing and one "
        "download), at most every 5 minutes",
    )
    parser.add_argument(
        "--credentials", type=Path, help="credential file (default .local.env)"
    )
    args = parser.parse_args(argv)
    if args.refresh_news and args.news is None:
        print("--refresh-news needs --news FILE.", file=sys.stderr)
        return 2
    if args.refresh_commute and args.commute is None:
        print("--refresh-commute needs --commute FILE.", file=sys.stderr)
        return 2
    if clock is None:
        clock = (lambda: now) if now else (lambda: datetime.now(UTC))
    started = clock()
    try:
        profile = load_home_profile(args.config)
        record, last_refresh = load_stored(args.output_dir / SNAPSHOT_NAME, started)
        commute_record, commute_last = load_stored_commute(
            args.output_dir / SNAPSHOT_NAME
        )
        commute = load_commute(args.commute) if args.commute else None
        news_records = load_stored_news(args.output_dir / SNAPSHOT_NAME)
        news_sources = load_sources(args.news) if args.news else None
        radar_config = (
            precipitation_briefing.load_config(args.radar)
            if args.radar
            else precipitation_briefing.DEFAULT_CONFIG
        )
        radar_record, radar_last = load_stored_radar(args.output_dir / SNAPSHOT_NAME)
        waste_record, waste_last = load_stored_waste(args.output_dir / SNAPSHOT_NAME)
        installation = load_installation(args.solar) if args.solar else None
        planning = load_settings(args.planning) if args.planning else None
        routines = (
            day_context.load_routines(args.routines)
            if args.routines
            else day_context.DEFAULT_ROUTINES
        )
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

    commute_missing = "not-refreshed" if commute else "not-configured"
    if args.refresh_commute and commute is not None:
        outcome = _refresh_commute(
            args, commute, started, commute_last, opener, ndw_opener, map_opener
        )
        if outcome is None:
            return 2
        commute_record, commute_last, commute_status = outcome
        status = max(status, commute_status)

    news_missing = "not-configured"
    if news_sources is not None:
        news_missing = "not-refreshed"
        if args.refresh_news:
            refreshed = news_briefing.refresh(
                news_sources,
                news_records,
                started,
                opener=news_opener,
                snapshot_dir=args.output_dir,
            )
            news_records = refreshed.records
            for problem in refreshed.problems:
                print(f"News: {problem}.", file=sys.stderr)
            if refreshed.skipped:
                print(
                    f"News: {refreshed.skipped} source(s) were requested less than "
                    "30 minutes ago; using the stored result."
                )
            if refreshed.photos:
                print(f"News: {refreshed.photos} photograph request(s) made.")
            if refreshed.problems:
                status = 1
        else:
            news_records = news_briefing.reconcile(
                news_sources, news_records, args.output_dir
            )
    elif news_records:
        news_missing = "not-refreshed"

    waste_address = profile.address if profile else None
    waste_key = (
        waste_briefing.home_key(waste_address)
        if profile is not None
        and isinstance(waste_address, DutchAddress)
        and profile.country_code == "NL"
        else None
    )
    if waste_record is not None and waste_record.get("homeKey") != waste_key:
        # Never present another home's calendar; the request cooldown still holds.
        waste_record = None
        waste_missing = "home-changed"
    elif waste_record is not None:
        waste_missing = "not-refreshed"
    elif not waste_last:
        waste_missing = "not-configured"
    else:
        waste_missing = (
            "unreachable" if waste_last.get("result") == "error" else "not-refreshed"
        )
    if args.refresh_waste:
        if waste_key is None or not isinstance(waste_address, DutchAddress):
            print(
                "Configuration error: --refresh-waste needs a Dutch home address.",
                file=sys.stderr,
            )
            return 2
        refreshed_waste = waste_briefing.refresh(
            waste_address, waste_record, waste_last, started, waste_fetch, timezone
        )
        waste_record, waste_last = refreshed_waste.record, refreshed_waste.last
        if refreshed_waste.skipped:
            print(
                "Waste calendar was requested less than 12 hours ago (2 hours after a "
                "failure); using the stored calendar."
            )
        elif refreshed_waste.problem:
            print(f"Waste: {refreshed_waste.problem}", file=sys.stderr)
            status = 1
        if refreshed_waste.unrecognised:
            print(
                "Waste: stream title(s) not recognised yet: "
                + ", ".join(refreshed_waste.unrecognised)
                + ". They are shown under HVC's name. Report the title only (no dates) "
                "to extend the list."
            )
        if waste_record is None and waste_last.get("result") == "error":
            waste_missing = "unreachable"
        elif waste_record is not None:
            waste_missing = "not-refreshed"

    radar_missing = "not-refreshed"
    coordinates = profile.coordinates if profile else None
    radar_point = (coordinates.latitude, coordinates.longitude) if coordinates else None
    radar_view = (
        precipitation_briefing.view_key(radar_point, radar_config)
        if radar_point
        else None
    )
    stored_view = _stored_radar_view(args.output_dir)
    if radar_record is not None and (radar_view is None or stored_view != radar_view):
        # Never present another household's or setting's radar.
        radar_record = None
        radar_missing = "home-changed"
    if args.refresh_radar:
        outcome_status, radar_record, radar_last = _refresh_radar(
            args,
            radar_point,
            radar_config,
            radar_record,
            radar_last,
            radar_view,
            stored_view,
            started,
            timezone,
            radar_opener,
            map_opener,
        )
        status = max(status, outcome_status)
        if outcome_status == 2:
            return 2
        radar_view_to_store = radar_view if radar_record is not None else None
    else:
        radar_view_to_store = None

    energy, energy_missing = _energy(args.zonneplan_cache or state_file_path())
    # One instant after every request, for the solar forecast and the snapshot alike:
    # the provider stamps its retrieval after `started`, so judging freshness at
    # `started` would see a negative age and call a fresh forecast stale.
    evaluated = clock()
    solar_production = (
        solar_briefing.not_configured()
        if installation is None
        else _solar_block(installation, profile, record, missing, evaluated, timezone)
    )
    snapshot = build_snapshot(
        args.config,
        evaluated,
        weather=record,
        last_refresh=last_refresh,
        missing=missing,
        energy=energy,
        energy_missing=energy_missing,
        commute=commute_record,
        commute_last_refresh=commute_last,
        commute_missing=commute_missing,
        news=news_records,
        news_missing=news_missing,
        radar=radar_record,
        radar_last_refresh=radar_last,
        radar_missing=radar_missing,
        solar_production=solar_production,
        planning=planning,
        routines=routines,
        waste=waste_record,
        waste_last_refresh=waste_last,
        waste_missing=waste_missing,
        network=(
            network_briefing.from_file(args.network_state, evaluated)
            if args.network_state
            else None
        ),
    )
    try:
        write_snapshot(args.output_dir, snapshot)
        if radar_view_to_store is not None:
            _replace(
                args.output_dir / RADAR_VIEW_NAME,
                json.dumps({"view": radar_view_to_store}) + "\n",
            )
        if fetched and home is not None:
            _replace(args.output_dir / HOME_NAME, json.dumps({"home": home}) + "\n")
    except OSError:
        print("Could not write the snapshot to the output directory.", file=sys.stderr)
        return 1
    weather = snapshot["weather"]
    household = snapshot["household"]
    commute_block = snapshot["commute"]
    news_block = snapshot["news"]
    assert isinstance(weather, dict) and isinstance(household, dict)
    assert isinstance(commute_block, dict) and isinstance(news_block, dict)
    radar_block = snapshot["precipitation"]
    assert isinstance(radar_block, dict)
    waste_block = snapshot["waste"]
    assert isinstance(waste_block, dict)
    print(
        "Morning Studio snapshot written "
        f"(weather: {weather['provenance']}, prices: {household['provenance']}, "
        f"commute: {commute_block['provenance']}, news: {news_block['provenance']}, "
        f"radar: {radar_block['provenance']}, "
        f"waste: {waste_block['provenance']})."
    )
    print("Reload the studio to use it.")
    return status


def _refresh_commute(
    args: argparse.Namespace,
    commute: Commute,
    started: datetime,
    last: dict[str, object] | None,
    opener: Callable[..., object] | None,
    ndw_opener: Callable[..., object] | None,
    map_opener: Callable[..., object] | None = None,
) -> tuple[dict[str, object] | None, dict[str, object] | None, int] | None:
    """One bounded request set; None when the run must stop with a usage error."""
    later = sorted(set(args.later))
    needed = here_routing.request_count(commute, later)
    if needed > here_routing.MAX_REQUESTS or any(
        not 0 < m <= here_routing.MAX_LATER_MINUTES for m in later
    ):
        print(
            f"At most {here_routing.MAX_REQUESTS} HERE requests per run, each later "
            f"departure 1 to {here_routing.MAX_LATER_MINUTES} minutes ahead; this "
            f"needs {needed}.",
            file=sys.stderr,
        )
        return None
    timezone = ZoneInfo(commute.timezone)
    allowed_at = _next_refresh(last, commute_briefing.MIN_REFRESH_INTERVAL)
    stored, _ = load_stored_commute(args.output_dir / SNAPSHOT_NAME)
    if allowed_at is not None and started < allowed_at:
        print(
            "The commute was requested less than 10 minutes ago; using the stored "
            f"estimate. Next request allowed after {_local(allowed_at, timezone)}."
        )
        return stored, last, 0
    try:
        key = here_routing.load_api_key(args.credentials)
    except local_credentials.CredentialFileError as error:
        print(error, file=sys.stderr)
        return None
    if not key:
        print(
            "Set HABIWISE_HERE_API_KEY in the environment or the credential file.",
            file=sys.stderr,
        )
        return None
    attempt: dict[str, object] = {"attemptedAt": _local(started, timezone)}
    try:
        collected = commute_briefing.refresh(
            commute,
            key,
            later_minutes=later,
            arrive_by=args.arrive_by,
            now=started,
            opener=opener,
            ndw_opener=ndw_opener,
            tiles=pdok_brt.TileStore(
                args.output_dir / BASEMAP_DIR, started, download=True, opener=map_opener
            )
            if commute.base_map
            else None,
        )
    except ValueError as error:
        print(error, file=sys.stderr)
        return None
    for problem in collected.problems:
        print(f"Commute: {problem}.", file=sys.stderr)
    if collected.block is None:
        attempt["result"] = "provider-error"
        print("The previous commute estimate was kept.", file=sys.stderr)
        return stored, attempt, 1
    attempt["result"] = "stored" if not collected.problems else "partial"
    return collected.block, attempt, 1 if collected.problems else 0


def _stored_radar_view(directory: Path) -> str | None:
    try:
        document = json.loads((directory / RADAR_VIEW_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    view = document.get("view") if isinstance(document, dict) else None
    return view if isinstance(view, str) else None


def _refresh_radar(
    args: argparse.Namespace,
    point: tuple[float, float] | None,
    config: precipitation_briefing.RadarConfig,
    record: dict[str, object] | None,
    last: dict[str, object] | None,
    view: str | None,
    stored_view: str | None,
    started: datetime,
    timezone: tzinfo,
    opener: Callable[..., object] | None,
    map_opener: Callable[..., object] | None = None,
) -> tuple[int, dict[str, object] | None, dict[str, object] | None]:
    """One bounded radar request set; status 2 means a usage error."""
    if point is None:
        print(
            "Configuration error: The radar needs manual home coordinates or a "
            "cached address resolution.",
            file=sys.stderr,
        )
        return 2, record, last
    allowed_at = _next_refresh(last, precipitation_briefing.MIN_REFRESH_INTERVAL)
    if allowed_at is not None and started < allowed_at:
        print(
            "The radar was requested less than 5 minutes ago; using the stored "
            f"nowcast. Next request allowed after {_local(allowed_at, timezone)}."
        )
        return 0, record, last
    try:
        key = knmi_radar.load_api_key(args.credentials)
    except local_credentials.CredentialFileError as error:
        print(error, file=sys.stderr)
        return 2, record, last
    if not key:
        print(knmi_radar.MISSING_KEY_MESSAGE, file=sys.stderr)
        return 2, record, last
    attempt: dict[str, object] = {"attemptedAt": _local(started, timezone)}
    result = precipitation_briefing.refresh(
        point,
        config,
        key,
        record,
        view is not None and view == stored_view,
        started,
        timezone,
        opener=opener,
        tiles=pdok_brt.TileStore(
            args.output_dir / BASEMAP_DIR, started, download=True, opener=map_opener
        ),
    )
    attempt["requests"] = result.requests
    if result.problem is not None:
        attempt["result"] = result.problem
        print(
            f"Radar: {result.problem}. The previous nowcast was kept.",
            file=sys.stderr,
        )
        return 1, dict(result.record) if result.record else None, attempt
    attempt["result"] = "stored"
    record = dict(result.record) if result.record else None
    if record is not None:
        print(
            f"Radar: {len(record['series'])} steps from {record['file']}, "  # type: ignore[arg-type]
            f"{result.requests} request(s)."
        )
        if result.map_problem is not None:
            print(
                f"Map: unavailable ({result.map_problem}); the radar is shown without it."
            )
        elif result.map_requests:
            print(
                f"Map: {result.map_requests} tile request(s) to PDOK, cached for 30 days."
            )
    return 0, record, attempt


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


def load_home_forecast(
    directory: Path, profile: HomeProfile | None, now: datetime
) -> tuple[dict[str, object] | None, str | None]:
    """Read the stored real forecast for this home, or say why there is none.

    Never returns another home's or a simulated forecast. A damaged or foreign
    snapshot raises `IncompatibleSnapshot`. The reason uses the snapshot's
    vocabulary: "not-refreshed", "home-changed", "missing-coordinates",
    "missing-home" or "simulated".
    """
    record, _ = load_stored(directory / SNAPSHOT_NAME, now)
    if record is None:
        return None, _missing_weather(profile)
    if record["provenance"] == "simulated":
        return None, "simulated"
    home = _home_key(profile)
    if home is None or _stored_home(directory) != home:
        return None, "home-changed" if home else _missing_weather(profile)
    return record, None


def _solar_block(
    installation: SolarInstallation,
    profile: HomeProfile | None,
    record: Mapping[str, object] | None,
    missing: str | None,
    now: datetime,
    timezone: tzinfo,
) -> dict[str, object]:
    """Expected solar production from the stored weather; never from simulated data."""
    if profile is None or profile.coordinates is None:
        return solar_briefing.unavailable(_missing_weather(profile))
    if record is None:
        return solar_briefing.unavailable(missing or "not-refreshed")
    if record["provenance"] == "simulated":
        return solar_briefing.unavailable("simulated")
    try:
        weather = weather_from_record(record)
    except (ValueError, KeyError, TypeError):
        return solar_briefing.unavailable("weather-unreadable")
    geometry = SolarGeometry(profile.coordinates, profile.timezone)
    forecast = forecast_solar(installation, geometry, weather, now)
    return solar_briefing.block(forecast, timezone)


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


def _next_refresh(
    last_refresh: Mapping[str, object] | None,
    interval: timedelta = MIN_REFRESH_INTERVAL,
) -> datetime | None:
    attempted = last_refresh.get("attemptedAt") if last_refresh else None
    if attempted is None:
        return None
    if not isinstance(attempted, str):
        raise ValueError("attemptedAt must be a string")
    instant = datetime.fromisoformat(attempted)
    if instant.utcoffset() is None:
        raise ValueError("attemptedAt needs an offset")
    return instant + interval


def _local(instant: datetime, timezone: tzinfo) -> str:
    return instant.astimezone(timezone).isoformat()


def _replace(path: Path, text: str) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


if __name__ == "__main__":
    raise SystemExit(main())
