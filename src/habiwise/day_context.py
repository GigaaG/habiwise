"""What part of the day it is, as display-neutral data for the Morning Studio.

A household display should stay useful all day, not only in the morning. This
module turns the local date and the household's daily routines into a small
`context` block of the snapshot: the day type, the parts of the day with their
local start and end, and the window in which commute advice is still relevant.

The block is a schedule, not a verdict. The studio's clock keeps moving while
the snapshot stays the same, so clients select the current part of the day
from the listed boundaries and never need another provider request. `phase` and
`commute.relevant` only describe the moment the snapshot was built.

Nothing here knows whether anybody is at home or at work. Commute advice is
relevant on configured workdays inside the configured window, never because of
a presumed location. Public and school holidays are not consulted yet (#27,
#28), so a holiday on a workday is still treated as a workday.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from pathlib import Path
from typing import Any

from habiwise.startup import ConfigurationError

PHASES = ("night", "morning", "midday", "dinner", "evening")
"""Parts of the day in order; `night` runs from midnight to the start of the morning."""
WEEKDAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")

STANDARD = "standard"
FILLED = "filled"


@dataclass(frozen=True, slots=True)
class Routines:
    """The household's daily rhythm; every default is an assumption, not a measurement."""

    workdays: tuple[int, ...] = (0, 1, 2, 3, 4)
    """Weekday numbers (Monday is 0) on which commute advice may be relevant."""
    morning_from: time = time(5, 0)
    midday_from: time = time(12, 0)
    dinner_from: time = time(17, 0)
    evening_from: time = time(20, 0)
    commute_from: time = time(5, 0)
    commute_until: time = time(10, 0)
    origins: Mapping[str, str] | None = None
    """Per setting: `standard` or `filled`, for the documentation of provenance."""


DEFAULT_ROUTINES = Routines()
_BOUNDARIES = ("morning_from", "midday_from", "dinner_from", "evening_from")


def _local(day: date, at: time, timezone: tzinfo) -> datetime:
    return datetime.combine(day, at, tzinfo=timezone)


def phase_at(
    now: datetime, timezone: tzinfo, routines: Routines = DEFAULT_ROUTINES
) -> str:
    """The part of the day at `now`, by the household's local clock."""
    clock = now.astimezone(timezone).time().replace(tzinfo=None)
    result = "night"
    for phase, boundary in zip(PHASES[1:], _BOUNDARIES, strict=True):
        if clock >= getattr(routines, boundary):
            result = phase
    return result


def commute_relevant(
    now: datetime, timezone: tzinfo, routines: Routines = DEFAULT_ROUTINES
) -> bool:
    """Whether commute advice still makes sense: a workday, inside the commute window."""
    local = now.astimezone(timezone)
    if local.weekday() not in routines.workdays:
        return False
    clock = local.time().replace(tzinfo=None)
    return routines.commute_from <= clock < routines.commute_until


def build(
    now: datetime, timezone: tzinfo, routines: Routines = DEFAULT_ROUTINES
) -> dict[str, Any]:
    """The `context` block for the local day of `now`.

    Boundaries are absolute instants with the local offset, so a daylight-saving
    change needs no special case. The block is valid until local midnight.
    """
    local = now.astimezone(timezone)
    day = local.date()
    midnight = _local(day + timedelta(days=1), time(0, 0), timezone)
    starts = [_local(day, time(0, 0), timezone)]
    starts += [_local(day, getattr(routines, name), timezone) for name in _BOUNDARIES]
    ends = [*starts[1:], midnight]
    commute = {
        "relevantFrom": _local(day, routines.commute_from, timezone).isoformat(),
        "relevantUntil": _local(day, routines.commute_until, timezone).isoformat(),
    }
    workday = day.weekday() in routines.workdays
    return {
        "date": day.isoformat(),
        "weekday": WEEKDAY_NAMES[day.weekday()],
        "dayType": "workday" if workday else "free",
        "phase": phase_at(now, timezone, routines),
        "phases": [
            {"id": phase, "from": begin.isoformat(), "until": end.isoformat()}
            for phase, begin, end in zip(PHASES, starts, ends, strict=True)
        ],
        "commute": {
            "relevant": commute_relevant(now, timezone, routines),
            "window": commute if workday else None,
        },
        "validUntil": midnight.isoformat(),
        "origins": dict(routines.origins or {}),
    }


# -- optional private routines file -------------------------------------------


def load_routines(path: Path) -> Routines:
    """Read and validate a local routines file."""
    try:
        with path.open("rb") as file:
            table = tomllib.load(file)
    except OSError:
        raise ConfigurationError(
            "Cannot read the routines file. Check its path and permissions."
        ) from None
    except UnicodeDecodeError:
        raise ConfigurationError("The routines file must be UTF-8 TOML.") from None
    except (tomllib.TOMLDecodeError, ValueError):
        raise ConfigurationError("Invalid routines TOML.") from None
    return parse_routines(table)


def parse_routines(table: Mapping[str, object]) -> Routines:
    unknown = set(table) - {"routines"}
    if unknown:
        raise ConfigurationError(
            "The routines file may only contain a [routines] table."
        )
    body = table.get("routines", {})
    if not isinstance(body, Mapping):
        raise ConfigurationError("routines must be a table.")
    allowed = {
        "workdays",
        "morning_from",
        "midday_from",
        "dinner_from",
        "evening_from",
        "commute_from",
        "commute_until",
    }
    extra = set(body) - allowed
    if extra:
        raise ConfigurationError(f"Unknown routines setting: {sorted(extra)[0]}.")
    values: dict[str, Any] = {}
    origins: dict[str, str] = {}
    for key in allowed - {"workdays"}:
        default = getattr(DEFAULT_ROUTINES, key)
        if key in body:
            values[key] = _clock(body[key], key)
            origins[key] = FILLED
        else:
            values[key] = default
            origins[key] = STANDARD
    if "workdays" in body:
        values["workdays"] = _workdays(body["workdays"])
        origins["workdays"] = FILLED
    else:
        origins["workdays"] = STANDARD
    cuts = [values[name] for name in _BOUNDARIES]
    if cuts != sorted(set(cuts)):
        raise ConfigurationError(
            "morning_from, midday_from, dinner_from and evening_from must rise in that order."
        )
    start = values.get("commute_from", DEFAULT_ROUTINES.commute_from)
    end = values.get("commute_until", DEFAULT_ROUTINES.commute_until)
    if start >= end:
        raise ConfigurationError("commute_from must be earlier than commute_until.")
    return Routines(origins=origins, **values)


def _clock(value: object, key: str) -> time:
    if not isinstance(value, str) or not _TIME.fullmatch(value):
        raise ConfigurationError(f"{key} must be a time such as 07:30.")
    return time(int(value[:2]), int(value[3:]))


def _workdays(value: object) -> tuple[int, ...]:
    if not isinstance(value, list) or not value:
        raise ConfigurationError('workdays must be a list such as ["mon", "tue"].')
    days: set[int] = set()
    for item in value:
        if not isinstance(item, str) or item.lower() not in WEEKDAY_NAMES:
            raise ConfigurationError(
                "workdays may contain only mon, tue, wed, thu, fri, sat and sun."
            )
        days.add(WEEKDAY_NAMES.index(item.lower()))
    return tuple(sorted(days))
