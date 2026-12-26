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
a presumed location. Dutch public holidays are calculated here, without any
service; school holidays are not consulted (#28), and the household lists single
days off itself.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping, Sequence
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


def easter(year: int) -> date:
    """Easter Sunday in the Gregorian calendar (anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = divmod(b, 4)
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month, day = divmod(h + ell - 7 * m + 114, 31)
    return date(year, month, day + 1)


def dutch_holidays(year: int) -> dict[date, str]:
    """The Dutch public holidays of `year`, calculated; no service is consulted.

    Nieuwjaarsdag, both Easter and Whit days, Koningsdag (26 April when the 27th
    is a Sunday), Hemelvaartsdag and both Christmas days. Bevrijdingsdag is a
    day off in years divisible by five only (many employers give it every year;
    add 5 May in `days_off` for that). Goede Vrijdag is not a public holiday.
    """
    paas = easter(year)
    koning = date(year, 4, 27)
    if koning.weekday() == 6:
        koning = date(year, 4, 26)
    days = {
        date(year, 1, 1): "new-year",
        paas: "easter",
        paas + timedelta(days=1): "easter-monday",
        koning: "kings-day",
        paas + timedelta(days=39): "ascension",
        paas + timedelta(days=49): "whit-sunday",
        paas + timedelta(days=50): "whit-monday",
        date(year, 12, 25): "christmas",
        date(year, 12, 26): "boxing-day",
    }
    if year % 5 == 0:
        days[date(year, 5, 5)] = "liberation-day"
    return days


# -- which cards belong to which part of the day ------------------------------

MAX_CARDS = 3
"""The first scene shows at most this many cards."""
CARD_GROUPS: dict[str, tuple[str, ...]] = {
    "commute": ("commute",),
    "appliance": ("dishwasher", "washer", "dryer", "robot-vacuum"),
    "clothing": ("clothing",),
    "waste": ("waste",),
    "weather-alert": ("frost",),
}
"""Advice kinds (prefixes) per group. Any other advice with the tone `alert` is a
weather alert, and what remains (umbrella, raincoat, ...) is plain `weather`."""
CARDS_BY_PHASE: dict[str, tuple[str, ...]] = {
    "night": ("weather-alert",),
    "morning": (
        "commute",
        "weather-alert",
        "waste",
        "weather",
        "clothing",
        "appliance",
    ),
    "midday": ("weather-alert", "weather", "appliance"),
    "dinner": ("weather-alert", "waste", "weather", "appliance"),
    "evening": ("weather-alert", "waste", "appliance"),
}
"""The morning leaves and dresses; the afternoon plans the machines and watches the
weather turn; the evening looks at tonight. Clothing is advice for leaving the
house, so it is never shown after noon, and nothing is made up when no card of an
allowed group exists. The bin card belongs to the evening before a collection (from
dinner on) and to the morning of it; the snapshot's own windows say exactly when."""


def card_group(kind: str, tone: str | None = None) -> str:
    for group, prefixes in CARD_GROUPS.items():
        if kind.startswith(prefixes):
            return group
    return "weather-alert" if tone == "alert" else "weather"


def select_cards[T: Mapping[str, Any]](phase: str, cards: Sequence[T]) -> list[T]:
    """The cards that matter in `phase`, in the order given, at most `MAX_CARDS`."""
    allowed = CARDS_BY_PHASE.get(phase, CARDS_BY_PHASE["morning"])
    chosen = [c for c in cards if card_group(str(c["kind"]), c.get("tone")) in allowed]
    return chosen[:MAX_CARDS]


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
    holidays: bool = True
    """Treat Dutch public holidays as days without commute advice."""
    days_off: tuple[date, ...] = ()
    """Single days the household is free (leave, a bridge day), as local dates."""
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


def day_kind(
    day: date, routines: Routines = DEFAULT_ROUTINES
) -> tuple[str, str | None]:
    """`workday` or `free` for a local date, and why it is free when that is known."""
    if day in routines.days_off:
        return "free", "day-off"
    if routines.holidays:
        holiday = dutch_holidays(day.year).get(day)
        if holiday is not None:
            return "free", holiday
    if day.weekday() not in routines.workdays:
        return "free", None
    return "workday", None


def commute_relevant(
    now: datetime, timezone: tzinfo, routines: Routines = DEFAULT_ROUTINES
) -> bool:
    """Whether commute advice still makes sense: a workday, inside the commute window."""
    local = now.astimezone(timezone)
    if day_kind(local.date(), routines)[0] != "workday":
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
    kind, reason = day_kind(day, routines)
    workday = kind == "workday"
    return {
        "date": day.isoformat(),
        "weekday": WEEKDAY_NAMES[day.weekday()],
        "dayType": kind,
        "freeBecause": reason,
        "tomorrow": _tomorrow(day + timedelta(days=1), routines),
        "phase": phase_at(now, timezone, routines),
        "phases": [
            {"id": phase, "from": begin.isoformat(), "until": end.isoformat()}
            for phase, begin, end in zip(PHASES, starts, ends, strict=True)
        ],
        "commute": {
            "relevant": commute_relevant(now, timezone, routines),
            "window": commute if workday else None,
        },
        "cards": {
            "max": MAX_CARDS,
            "groups": {
                group: list(prefixes) for group, prefixes in CARD_GROUPS.items()
            },
            "phases": {phase: list(groups) for phase, groups in CARDS_BY_PHASE.items()},
        },
        "validUntil": midnight.isoformat(),
        "origins": dict(routines.origins or {}),
    }


def _tomorrow(day: date, routines: Routines) -> dict[str, Any]:
    kind, reason = day_kind(day, routines)
    return {
        "date": day.isoformat(),
        "weekday": WEEKDAY_NAMES[day.weekday()],
        "dayType": kind,
        "freeBecause": reason,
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
        "holidays",
        "days_off",
    }
    extra = set(body) - allowed
    if extra:
        raise ConfigurationError(f"Unknown routines setting: {sorted(extra)[0]}.")
    values: dict[str, Any] = {}
    origins: dict[str, str] = {}
    for key in _BOUNDARIES + ("commute_from", "commute_until"):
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
    if "holidays" in body:
        if not isinstance(body["holidays"], bool):
            raise ConfigurationError("holidays must be true or false.")
        values["holidays"] = body["holidays"]
        origins["holidays"] = FILLED
    else:
        origins["holidays"] = STANDARD
    if "days_off" in body:
        values["days_off"] = _days_off(body["days_off"])
        origins["days_off"] = FILLED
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


def _days_off(value: object) -> tuple[date, ...]:
    if not isinstance(value, list):
        raise ConfigurationError('days_off must be a list such as ["2026-12-28"].')
    days: set[date] = set()
    for item in value:
        if isinstance(item, date) and not isinstance(item, datetime):
            days.add(item)  # a TOML date literal
        elif isinstance(item, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", item):
            try:
                days.add(date.fromisoformat(item))
            except ValueError:
                raise ConfigurationError(
                    f"days_off holds an invalid date: {item}."
                ) from None
        else:
            raise ConfigurationError("days_off must hold dates such as 2026-12-28.")
    return tuple(sorted(days))
