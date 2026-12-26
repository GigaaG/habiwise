"""The refresh jobs of one household folder.

A folder holds the household's private files under fixed names. A source runs
only when its file or key exists, so a household that has not set up news or
solar simply has no such job. Commute is opt-in on top of that, because every
refresh makes paid HERE requests whose cost is not settled.
"""

import importlib.util
import os
import tomllib
from collections.abc import Callable
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo

from habiwise import (
    _growatt_cli,
    day_context,
    growatt,
    here_routing,
    knmi_radar,
    local_credentials,
    morning_studio,
    zonneplan,
    zonneplan_cache,
)
from habiwise.runtime import Job, invoke
from habiwise.startup import ConfigurationError, load_home_profile

HOUSEHOLD = "household.local.toml"
PLANNING = "planning.local.toml"
SOLAR = "solar.local.toml"
NEWS = "news.local.toml"
COMMUTE = "commute.local.toml"
ROUTINES = "routines.local.toml"
RADAR = "radar.local.toml"
SETTINGS = "runtime.local.toml"
DATA = "data"

DEFAULT_SOURCES = {
    "weather": True,
    "news": True,
    "radar": True,
    "zonneplan": True,
    "growatt": True,
    "commute": False,
}
"""Commute stays off until the household turns it on in `runtime.local.toml`."""

EVERY = {
    "zonneplan": timedelta(minutes=5),
    "growatt": timedelta(minutes=15),
    "weather": timedelta(minutes=15),
    "radar": timedelta(minutes=5),
    "news": timedelta(minutes=30),
    "commute": timedelta(minutes=10),
    "snapshot": timedelta(minutes=5),
}
"""The slowest rhythm the providers' own limits allow, or slower; never faster."""


def enabled_sources(home: Path) -> dict[str, bool]:
    """Read `[sources]` from the household's runtime settings; unreadable means defaults."""
    chosen = dict(DEFAULT_SOURCES)
    try:
        table = tomllib.loads((home / SETTINGS).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return chosen
    sources = table.get("sources")
    if isinstance(sources, dict):
        for name in chosen:
            if isinstance(sources.get(name), bool):
                chosen[name] = sources[name]
    return chosen


def has_credential(name: str) -> bool:
    """Whether a key is set, without ever reading its value out."""
    if os.environ.get(name):
        return True
    file = local_credentials.credentials_file()
    if file is None:
        return False
    try:
        return bool(local_credentials.read_values(file).get(name))
    except (OSError, local_credentials.CredentialFileError, ValueError):
        return False


def build_jobs(home: Path) -> list[Job]:
    """Jobs for what is set up in `home`. The studio snapshot is rebuilt last."""
    choose = enabled_sources(home)
    household = home / HOUSEHOLD
    if not household.is_file():
        return []
    data = home / DATA
    common = [str(household), "--output-dir", str(data)]
    for flag, name in (
        ("--planning", PLANNING),
        ("--solar", SOLAR),
        ("--routines", ROUTINES),
        ("--radar", RADAR),
        ("--news", NEWS),
    ):
        if (home / name).is_file():
            common += [flag, str(home / name)]
    commute_on = choose["commute"] and (home / COMMUTE).is_file()
    if commute_on:
        common += ["--commute", str(home / COMMUTE)]

    def studio(*flags: str) -> Callable[[], tuple[int, str]]:
        return lambda: invoke(morning_studio.main, [*common, *flags])

    jobs: list[Job] = []
    if choose["zonneplan"] and zonneplan_cache.state_file_path().is_file():
        jobs.append(
            Job(
                "zonneplan",
                EVERY["zonneplan"],
                lambda: invoke(zonneplan.main, ["refresh", "--section", "all"]),
            )
        )
    if choose["growatt"] and _growatt_ready():
        jobs.append(
            Job(
                "growatt",
                EVERY["growatt"],
                lambda: invoke(_growatt_cli.main, ["fetch", str(household)]),
            )
        )
    if choose["weather"]:
        jobs.append(Job("weather", EVERY["weather"], studio("--refresh")))
    if choose["news"] and (home / NEWS).is_file():
        jobs.append(Job("news", EVERY["news"], studio("--refresh-news")))
    if choose["radar"] and _radar_ready():
        jobs.append(Job("radar", EVERY["radar"], studio("--refresh-radar")))
    if commute_on and has_credential(here_routing.API_KEY_ENV):
        jobs.append(
            Job(
                "commute",
                EVERY["commute"],
                studio("--refresh-commute"),
                when=lambda now: _commute_relevant(home, now),
            )
        )
    jobs.append(Job("snapshot", EVERY["snapshot"], studio()))
    return jobs


def _growatt_ready() -> bool:
    return has_credential(growatt.TOKEN_ENV)


def _radar_ready() -> bool:
    return (
        has_credential(knmi_radar.API_KEY_ENV)
        and importlib.util.find_spec("h5py") is not None
    )


def _commute_relevant(home: Path, now: datetime) -> bool:
    routines = (
        day_context.load_routines(home / ROUTINES)
        if (home / ROUTINES).is_file()
        else day_context.DEFAULT_ROUTINES
    )
    return day_context.commute_relevant(now, _timezone(home), routines)


def _timezone(home: Path) -> tzinfo:
    try:
        profile = load_home_profile(home / HOUSEHOLD)
    except ConfigurationError:
        profile = None
    return profile.timezone if profile else ZoneInfo("Europe/Amsterdam")
