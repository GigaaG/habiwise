"""The refresh jobs of one household folder.

A folder holds the household's private files under fixed names. A source runs
only when its file or key exists, so a household that has not set up news or
solar simply has no such job. Commute is opt-in on top of that, because every
refresh makes paid HERE requests whose cost is not settled.
"""

import importlib.util
import json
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
    network_briefing,
    network_check,
    network_health,
    zonneplan,
    zonneplan_cache,
)
from habiwise.home import DutchAddress
from habiwise.runtime import Job, Scheduler, invoke
from habiwise.startup import ConfigurationError, load_home_profile

HOUSEHOLD = "household.local.toml"
PLANNING = "planning.local.toml"
SOLAR = "solar.local.toml"
NEWS = "news.local.toml"
COMMUTE = "commute.local.toml"
ROUTINES = "routines.local.toml"
NETWORK = "network.local.toml"
"""Optional: targets and thresholds. Without it the built-in settings apply."""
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
    "waste": True,
    "network": False,
}
"""Commute stays off until the household turns it on in `runtime.local.toml`: it
makes paid HERE requests. Network checks are opt-in as well: they contact public hosts
(see `network_health.NetworkConfig`). The maintainer allowed the automatic HVC waste lookup
(2026-12-26); it runs twice a day and the phone can switch it off."""

EVERY = {
    "zonneplan": timedelta(minutes=5),
    "growatt": timedelta(minutes=15),
    "weather": timedelta(minutes=15),
    "radar": timedelta(minutes=5),
    "news": timedelta(minutes=30),
    "commute": timedelta(minutes=10),
    "waste": timedelta(hours=12),
    "network": timedelta(hours=network_health.DEFAULT_INTERVAL_HOURS),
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
    network_state = data / network_briefing.STATE_NAME
    if choose["network"]:
        common += ["--network-state", str(network_state)]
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
    if choose["waste"] and _has_dutch_address(home / HOUSEHOLD):
        jobs.append(Job("waste", EVERY["waste"], studio("--refresh-waste")))
    if choose["network"]:
        config_file = home / NETWORK if (home / NETWORK).is_file() else None
        settings = [str(config_file)] if config_file else ["--defaults"]
        jobs.append(
            Job(
                "network",
                EVERY["network"],
                lambda: _network_run(settings, network_state, data / "network-recheck"),
                after_success=lambda: network_check.service_interval(
                    config_file, network_state
                ),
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


SOURCES = (
    "weather",
    "news",
    "radar",
    "zonneplan",
    "growatt",
    "commute",
    "waste",
    "network",
)


def write_enabled(home: Path, name: str, enabled: bool) -> None:
    """Switch one source on or off in `runtime.local.toml`, keeping the others."""
    if name not in DEFAULT_SOURCES:
        raise ValueError
    chosen = enabled_sources(home)
    chosen[name] = enabled
    lines = ["[sources]", *(f"{n} = {str(chosen[n]).lower()}" for n in SOURCES)]
    local_credentials.write_private_text(home / SETTINGS, "\n".join(lines) + "\n")


def describe(
    home: Path, report: list[dict[str, object]], now: datetime
) -> list[dict[str, object]]:
    """What the settings screen says about each source, as codes the screen words."""
    chosen = enabled_sources(home)
    ran = {str(item["name"]): item for item in report}
    detail = _network_detail(home, now) if chosen["network"] else None
    internet_down = bool(detail and "internet-unreachable" in detail["problems"])  # type: ignore[operator]
    result: list[dict[str, object]] = []
    for name in SOURCES:
        entry: dict[str, object] = {"id": name, "enabled": chosen[name]}
        missing = _missing(home, name)
        job = ran.get(name)
        if not chosen[name]:
            state = "off"
        elif missing is not None:
            state, entry["needs"] = "setup", missing
        elif job is None:
            state = "starting"
        elif job["lastRun"] is None:
            state = (
                "outside-window"
                if name == "commute" and not _commute_relevant(home, now)
                else "starting"
            )
        else:
            entry["lastRun"] = job["lastRun"]
            # A command that skips a request because of its cooldown also succeeds,
            # so "working" is judged on what the snapshot holds, not on the exit status.
            if job["ok"] and _fresh(home, name):
                state = "ok"
            else:
                state = "problem" if not job["ok"] else "nodata"
                entry["next"] = job["next"]
                if not job["ok"]:
                    entry["reason"] = _reason(str(job["message"]))
        if internet_down and name != "network" and state in ("problem", "nodata"):
            # One cause, one message: the network source says there is no internet.
            state = "offline"
            entry.pop("reason", None)
        entry["state"] = state
        if name == "network" and detail is not None:
            entry["network"] = detail
        result.append(entry)
    return result


def _network_run(settings: list[str], state: Path, flag: Path) -> tuple[int, str]:
    """Run the check; a flag left by `ConnectionWatch` makes it measure now, once."""
    force = flag.exists()
    flag.unlink(missing_ok=True)
    return invoke(
        network_check.main,
        [*settings, "--state", str(state), *(["--force"] if force else [])],
    )


class ConnectionWatch:
    """Starts a network check at once when several sources cannot connect, so a fault that
    began just after a good measurement is seen in minutes, not at the next scheduled run.

    Only connection failures count (not keys, limits or configuration), from at least two
    different sources within `WINDOW`, and extra checks keep `FLOOR` apart.
    """

    WINDOW = timedelta(minutes=15)
    FLOOR = timedelta(minutes=10)
    MIN_SOURCES = 2
    IGNORED = ("network", "snapshot")

    def __init__(self, home: Path) -> None:
        self.flag = home / DATA / "network-recheck"
        self.failed: dict[str, datetime] = {}
        self.last: datetime | None = None

    def __call__(
        self, scheduler: Scheduler, name: str, status: int, message: str, now: datetime
    ) -> None:
        if name in self.IGNORED:
            return
        if status == 0 or _reason(message) != "unreachable":
            self.failed.pop(name, None)
            return
        self.failed[name] = now
        recent = [n for n, at in self.failed.items() if now - at <= self.WINDOW]
        job = scheduler.states.get("network")
        if (
            job is None
            or len(recent) < self.MIN_SOURCES
            or (self.last is not None and now - self.last < self.FLOOR)
        ):
            return
        self.last = now
        self.flag.parent.mkdir(parents=True, exist_ok=True)
        self.flag.write_text("", encoding="utf-8")
        job.due = min(job.due, now)


def _network_detail(home: Path, now: datetime) -> dict[str, object]:
    """What the network source measures and what it currently finds, as codes."""
    try:
        config = (
            network_health.load_config(home / NETWORK)
            if (home / NETWORK).is_file()
            else network_health.NetworkConfig()
        )
    except (OSError, ValueError, tomllib.TOMLDecodeError):
        config = network_health.NetworkConfig()
    block = network_briefing.from_file(home / DATA / network_briefing.STATE_NAME, now)
    return {
        "targets": list(config.targets),
        "problems": block.get("problems", []) if block["provenance"] == "real" else [],
        "unknown": block.get("unknown", []),
    }


_BLOCKS = {
    "weather": "weather",
    "zonneplan": "household",
    "news": "news",
    "radar": "precipitation",
    "commute": "commute",
    "waste": "waste",
    "network": "network",
}


def _fresh(home: Path, name: str) -> bool:
    """Whether the stored snapshot holds real, current data from this source."""
    block = _BLOCKS.get(name)
    if block is None:
        return True  # Growatt feeds a local store, not the studio snapshot
    try:
        snapshot = json.loads(
            (home / DATA / morning_studio.SNAPSHOT_NAME).read_text(encoding="utf-8")
        )
        provenance = snapshot[block]["provenance"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return provenance == "real" or (
        isinstance(provenance, dict) and provenance.get("status") == "real"
    )


def _reason(message: str) -> str:
    """A kind of failure the screen can put in plain words; the raw text stays here."""
    text = message.lower()
    for kind, needles in (
        ("rate-limited", ("rate", "too many", "429", "pause", "wait")),
        (
            "key-rejected",
            (
                "token",
                "key",
                "credential",
                "unauthor",
                "forbidden",
                "401",
                "403",
                "login",
            ),
        ),
        (
            "unreachable",
            (
                "unavailable",
                "could not be reached",
                "unreachable",
                "timed out",
                "network",
                "connection",
            ),
        ),
    ):
        if any(needle in text for needle in needles):
            return kind
    return "other"


def _has_dutch_address(path: Path) -> bool:
    try:
        profile = load_home_profile(path)
    except ConfigurationError:
        return False
    return profile is not None and isinstance(profile.address, DutchAddress)


def _missing(home: Path, name: str) -> dict[str, str] | None:
    """The one thing that is missing, for a person to read; never a value."""
    if not (home / HOUSEHOLD).is_file():
        return {"kind": "file", "name": HOUSEHOLD}
    if name == "news" and not (home / NEWS).is_file():
        return {"kind": "file", "name": NEWS}
    if name == "commute" and not (home / COMMUTE).is_file():
        return {"kind": "file", "name": COMMUTE}
    if name == "waste" and not _has_dutch_address(home / HOUSEHOLD):
        return {"kind": "address", "name": HOUSEHOLD}
    keys = {
        "radar": knmi_radar.API_KEY_ENV,
        "growatt": growatt.TOKEN_ENV,
        "commute": here_routing.API_KEY_ENV,
    }
    if name in keys and not has_credential(keys[name]):
        return {"kind": "key", "name": keys[name]}
    if name == "radar" and importlib.util.find_spec("h5py") is None:
        return {"kind": "package", "name": "h5py"}
    if name == "zonneplan" and not zonneplan_cache.state_file_path().is_file():
        return {"kind": "login", "name": "python -m habiwise.zonneplan login"}
    return None
