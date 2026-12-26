"""Household settings that a person can change from the phone.

Each function edits the existing private file in place (see `config_edit`), checks the
result with the same loader the rest of Habiwise uses, and keeps the previous content
beside it. An address is looked up once, here, so a typo is caught while the person is
still looking at the form.
"""

import re
import tomllib
from collections.abc import Callable, Mapping
from datetime import date
from pathlib import Path

from habiwise import config_edit, day_context, home_jobs
from habiwise.commute import load_commute
from habiwise.home import DutchAddress, HomeProfile, ResolvedAddress
from habiwise.home_cache import save_resolution
from habiwise.news import Source, load_sources
from habiwise.pdok import (
    MalformedResponse,
    ResolutionError,
    ServiceUnavailable,
    resolve_address,
)
from habiwise.startup import ConfigurationError, load_home_profile

type Resolver = Callable[[DutchAddress], ResolvedAddress]

DEFAULT_TIMEZONE = "Europe/Amsterdam"
MAX_DAYS_OFF = 60
KNOWN_FEEDS: dict[str, dict[str, object]] = {
    "nos": {
        "name": "NOS Nieuws",
        "url": "https://feeds.nos.nl/nosnieuwsalgemeen",
        "region": "NL",
        "scope": "national",
        "priority": 1,
    },
    "nh-noordkop": {
        "name": "NH Nieuws Noord-Kop",
        "url": "https://rss.nhnieuws.nl/rss/noordkop",
        "region": "NL-NH",
        "scope": "regional",
        "priority": 2,
    },
    "nh-alkmaar": {
        "name": "NH Nieuws Alkmaar",
        "url": "https://rss.nhnieuws.nl/rss/alkmaar",
        "region": "NL-NH",
        "scope": "regional",
        "priority": 3,
    },
}
"""The feeds whose address and terms were checked (docs/integrations/news-rss.md).
Photographs and introductions stay off, as everywhere else."""


class Problem(ValueError):
    """A reason a person can act on; never carries a file path or a value."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError):
        raise Problem("unreadable") from None


def _write(home: Path, name: str, text: str, check: Callable[[Path], object]) -> None:
    previous = home / name.replace(".local.toml", ".previous.local.toml")
    try:
        config_edit.write_checked(home / name, text, check, previous)
    except config_edit.EditRefused:
        raise Problem("refused") from None
    except OSError:
        raise Problem("unwritable") from None


def _address(fields: Mapping[str, object]) -> DutchAddress:
    number = fields.get("house_number")
    try:
        return DutchAddress.parse(
            fields.get("postal_code"),
            int(str(number).strip()),
            _blank(fields.get("house_letter")),
            _blank(fields.get("house_number_addition")),
        )
    except (ValueError, TypeError):
        raise Problem("address") from None


def _blank(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _resolve(address: DutchAddress, resolver: Resolver) -> ResolvedAddress:
    try:
        return resolver(address)
    except (ServiceUnavailable, MalformedResponse):
        raise Problem("lookup") from None
    except ResolutionError:
        raise Problem("not-found") from None
    except Exception:  # the lookup is a network call that can fail in any way
        raise Problem("lookup") from None


def _address_lines(address: DutchAddress) -> dict[str, object]:
    values: dict[str, object] = {
        "postal_code": address.postal_code,
        "house_number": address.house_number,
    }
    if address.house_letter:
        values["house_letter"] = address.house_letter
    if address.house_number_addition:
        values["house_number_addition"] = address.house_number_addition
    return values


def save_home(
    home: Path, fields: Mapping[str, object], resolver: Resolver = resolve_address
) -> dict[str, object]:
    """Set the home address: look it up, then write `[home]` and keep the rest."""
    address = _address(fields)
    resolution = _resolve(address, resolver)
    path = home / home_jobs.HOUSEHOLD
    text = config_edit.remove_table(_read(path), "home")
    lines = [
        "",
        "[home]",
        'country_code = "NL"',
        f'timezone = "{DEFAULT_TIMEZONE}"',
        "",
        "[home.address]",
        *(f"{k} = {config_edit.render(v)}" for k, v in _address_lines(address).items()),  # type: ignore[arg-type]
    ]
    text = text.rstrip("\n") + "\n" + "\n".join(lines) + "\n"

    def check(staged: Path) -> None:
        if load_home_profile(staged) is None:
            raise ValueError

    _write(home, home_jobs.HOUSEHOLD, text.lstrip("\n"), check)
    try:
        save_resolution(path, address, resolution)
    except OSError:
        raise Problem("unwritable") from None
    return {"address": resolution.canonical_address, "place": resolution.locality}


def save_work(
    home: Path, fields: Mapping[str, object], resolver: Resolver = resolve_address
) -> dict[str, object]:
    """Set the work address as the commute's destination; home is the origin."""
    try:
        profile = load_home_profile(home / home_jobs.HOUSEHOLD)
    except ConfigurationError:
        profile = None
    point = profile.coordinates if profile else None
    if point is None:
        raise Problem("no-home")
    address = _address(fields)
    resolution = _resolve(address, resolver)
    if resolution.coordinates is None:
        raise Problem("not-found")
    path = home / home_jobs.COMMUTE
    text = config_edit.set_keys(
        _read(path),
        None,
        {
            "origin": f"{point.latitude},{point.longitude}",
            "destination": f"{resolution.coordinates.latitude},"
            f"{resolution.coordinates.longitude}",
            "timezone": DEFAULT_TIMEZONE,
            "address": _address_text(address),
            "address_label": resolution.canonical_address or "",
        },
    )
    _write(home, home_jobs.COMMUTE, text, load_commute)
    return {"address": resolution.canonical_address}


def preview_address(
    fields: Mapping[str, object], resolver: Resolver = resolve_address
) -> dict[str, object]:
    """Look an address up without saving anything, so a typing error shows first."""
    resolution = _resolve(_address(fields), resolver)
    if resolution.coordinates is None:
        raise Problem("not-found")
    return {"address": resolution.canonical_address}


def _address_text(address: DutchAddress) -> str:
    return " ".join(
        part
        for part in (
            address.postal_code,
            f"{address.house_number}{address.house_letter or ''}",
            address.house_number_addition,
        )
        if part
    )


def save_routines(home: Path, document: Mapping[str, object]) -> None:
    """Workdays, the window in which commute advice matters, and days off."""
    days = document.get("workdays")
    off = document.get("days_off", [])
    if not isinstance(days, list) or not isinstance(off, list):
        raise Problem("invalid")
    if len(off) > MAX_DAYS_OFF:
        raise Problem("invalid")
    values: dict[str, config_edit.Value] = {
        "workdays": [str(d) for d in days],
        "commute_from": str(document.get("commute_from", "")),
        "commute_until": str(document.get("commute_until", "")),
        "days_off": sorted({str(d) for d in off}),
    }
    path = home / home_jobs.ROUTINES
    text = config_edit.set_keys(_read(path), "routines", values)
    _write(home, home_jobs.ROUTINES, text, day_context.load_routines)


def set_feed(home: Path, ident: str, enabled: bool) -> None:
    """Switch a known news feed on or off; other feeds in the file stay as they are."""
    feed = KNOWN_FEEDS.get(ident)
    if feed is None:
        raise Problem("invalid")
    block = "\n".join(
        [
            "[[sources]]",
            f'id = "{ident}"',
            *(f"{k} = {config_edit.render(v)}" for k, v in feed.items()),  # type: ignore[arg-type]
            'language = "nl"',
            "enabled = true",
        ]
    )
    path = home / home_jobs.NEWS
    text = config_edit.set_source(_read(path), ident, block, enabled)
    if not config_edit.source_blocks(text):
        return  # switching off a feed that was never there writes nothing
    _write(home, home_jobs.NEWS, text, load_sources)


def read(home: Path) -> dict[str, object]:
    """What the phone shows: current values only, never a key or a coordinate."""
    return {
        "home": _read_home(home / home_jobs.HOUSEHOLD),
        "work": _read_work(home / home_jobs.COMMUTE),
        "routines": _read_routines(home / home_jobs.ROUTINES),
        "feeds": _read_feeds(home / home_jobs.NEWS),
    }


def _read_home(path: Path) -> dict[str, object] | None:
    try:
        profile: HomeProfile | None = load_home_profile(path)
    except ConfigurationError:
        return {"invalid": True}
    if profile is None or not isinstance(profile.address, DutchAddress):
        return None
    shown = _address_lines(profile.address)
    shown["resolved"] = profile.resolution is not None
    if profile.resolution:
        shown["place"] = profile.resolution.locality
        shown["label"] = profile.resolution.canonical_address
    return shown


def _read_work(path: Path) -> dict[str, object] | None:
    try:
        load_commute(path)
        table = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    text, label = table.get("address"), table.get("address_label")
    shown: dict[str, object] = {
        "label": label if isinstance(label, str) and label else None
    }
    found = re.fullmatch(
        r"(\d{4}) ?([A-Z]{2}) (\d{1,5})([A-Za-z]?)(?: (\S{1,6}))?",
        text if isinstance(text, str) else "",
    )
    if found:
        shown["postal_code"] = found[1] + found[2]
        shown["house_number"] = int(found[3])
        shown["house_letter"] = found[4]
        shown["house_number_addition"] = found[5] or ""
    return shown


def _read_routines(path: Path) -> dict[str, object]:
    try:
        routines = (
            day_context.load_routines(path)
            if path.is_file()
            else day_context.DEFAULT_ROUTINES
        )
    except ConfigurationError:
        routines = day_context.DEFAULT_ROUTINES
    return {
        "workdays": [day_context.WEEKDAY_NAMES[d] for d in routines.workdays],
        "commuteFrom": routines.commute_from.strftime("%H:%M"),
        "commuteUntil": routines.commute_until.strftime("%H:%M"),
        "daysOff": [d.isoformat() for d in routines.days_off if d >= date.today()],
    }


def _read_feeds(path: Path) -> list[dict[str, object]]:
    try:
        have: tuple[Source, ...] = load_sources(path) if path.is_file() else ()
    except ValueError:
        have = ()
    enabled = {s.id: s.enabled for s in have}
    feeds: list[dict[str, object]] = [
        {"id": ident, "name": feed["name"], "enabled": enabled.get(ident, False)}
        for ident, feed in KNOWN_FEEDS.items()
    ]
    feeds += [
        {"id": s.id, "name": s.name, "enabled": s.enabled, "custom": True}
        for s in have
        if s.id not in KNOWN_FEEDS
    ]
    return feeds
