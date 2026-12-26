"""The waste block of the Morning Studio snapshot.

Turns the stored HVC calendar into display-neutral data: the upcoming collection
days with the window in which a "put the bin out" card belongs, and an honest
label (real, stale or unavailable). Nothing is requested while a block is built;
`refresh` makes at most one set of HVC requests every twelve hours (two hours
after a failed attempt), and only when asked to. Dates are never invented: the
block says how far HVC's calendar is known to reach, so a calendar that ends at
New Year is reported as ending, not as "no more collections".

The record holds dates, stream numbers and kinds only. The address stays out of
the snapshot; a short fingerprint of it keeps a calendar from being shown for
another home.
"""

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any

from habiwise import waste
from habiwise.day_context import DEFAULT_ROUTINES, Routines
from habiwise.home import DutchAddress
from habiwise.hvc import HvcError
from habiwise.waste import WasteSchedule

REFRESH_INTERVAL = timedelta(hours=12)
"""After a stored result: HVC publishes a calendar per year and rarely changes it."""
RETRY_INTERVAL = timedelta(hours=2)
"""After a failed attempt."""
FRESH = timedelta(days=7)
VALID = timedelta(days=35)
"""A calendar older than this is not shown at all: a collection date may have moved."""
HORIZON = timedelta(days=60)
ENDS_SOON = timedelta(days=21)
"""Within this distance of the end of the known calendar the household is told."""

type Block = dict[str, Any]


def unavailable(reason: str) -> Block:
    return {"provenance": "unavailable", "reason": reason}


def home_key(address: DutchAddress) -> str:
    """Fingerprint of the address: never shows a calendar for another home."""
    text = "|".join(
        str(part)
        for part in (
            address.postal_code,
            address.house_number,
            address.house_letter,
            address.house_number_addition,
        )
    )
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def record_from(schedule: WasteSchedule, now: datetime, key: str) -> Block:
    collections: list[Block] = []
    for item in schedule.collections:
        kind = waste.classify(item.waste_type)
        collections.append(
            {
                "date": item.collection_date.isoformat(),
                "stream": item.provider_stream_id,
                "kind": kind,
                "name": waste.short_name(kind, item.waste_type),
            }
        )
    return {
        "source": "HVC",
        "homeKey": key,
        "retrievedAt": now.astimezone(UTC).isoformat(),
        "coveredUntil": schedule.covered_until.isoformat(),
        "collections": collections,
    }


@dataclass(frozen=True)
class Refreshed:
    record: Block | None
    last: Block
    problem: str | None = None
    skipped: bool = False
    unrecognised: tuple[str, ...] = ()
    """Stream titles seen for the first time that Habiwise does not recognise."""


def next_attempt(last: Mapping[str, Any] | None) -> datetime | None:
    """The earliest moment of the next request, or None when none is recorded."""
    if not last or "attemptedAt" not in last:
        return None
    wait = REFRESH_INTERVAL if last.get("result") == "stored" else RETRY_INTERVAL
    return datetime.fromisoformat(last["attemptedAt"]) + wait


def refresh(
    address: DutchAddress,
    record: Block | None,
    last: Block | None,
    now: datetime,
    fetch: Callable[[DutchAddress, date], WasteSchedule],
    timezone: tzinfo,
) -> Refreshed:
    """One bounded attempt; a failure or a shorter calendar keeps the stored record."""
    allowed = next_attempt(last)
    if allowed is not None and now < allowed:
        return Refreshed(record, dict(last or {}), skipped=True)
    attempt: Block = {"attemptedAt": now.astimezone(UTC).isoformat()}
    reported = [str(t) for t in (last or {}).get("reportedTitles", [])]
    if reported:
        attempt["reportedTitles"] = reported
    try:
        schedule = fetch(address, now.astimezone(timezone).date())
    except HvcError as error:
        attempt["result"] = "error"
        return Refreshed(
            record, attempt, problem=f"{error} The stored calendar was kept."
        )
    key = home_key(address)
    fresh = record_from(schedule, now, key)
    if (
        record is not None
        and record.get("homeKey") == key
        and record["coveredUntil"] > fresh["coveredUntil"]
    ):
        # The next year was published before and is not now: keep what is known.
        attempt["result"] = "kept"
        return Refreshed(
            record,
            attempt,
            problem="HVC no longer lists the next year; kept the stored calendar",
        )
    attempt["result"] = "stored"
    # Unknown stream titles are reported once, locally and by title only, so that the list of
    # recognised kinds can later be extended from real data.
    titles = sorted(
        {str(c["name"]) for c in fresh["collections"] if c["kind"] == "other"}
    )
    new = tuple(t for t in titles if t not in reported)
    if new:
        attempt["reportedTitles"] = sorted({*reported, *new})
    return Refreshed(fresh, attempt, unrecognised=new)


def _at(day: date, clock: time, timezone: tzinfo) -> datetime:
    return datetime.combine(day, clock, tzinfo=timezone)


def build(
    record: Mapping[str, Any] | None,
    last: Mapping[str, Any] | None,
    now: datetime,
    timezone: tzinfo,
    routines: Routines = DEFAULT_ROUTINES,
    *,
    missing: str = "not-configured",
) -> Block:
    """The `waste` block at `now`; `missing` says why there is no record."""
    if record is None:
        block = unavailable(missing)
        if last:
            block["lastRefresh"] = dict(last)
        return block
    retrieved = datetime.fromisoformat(record["retrievedAt"])
    age = now - retrieved
    if age < timedelta(minutes=-2):
        return {**unavailable("clock"), "stored": dict(record)}
    if age > VALID:
        block = unavailable("expired")
        block["retrievedAt"] = retrieved.astimezone(UTC).isoformat()
        block["stored"] = dict(record)
        if last:
            block["lastRefresh"] = dict(last)
        return block
    today = now.astimezone(timezone).date()
    covered = date.fromisoformat(record["coveredUntil"])
    days: dict[str, list[Block]] = {}
    for item in record["collections"]:
        day = date.fromisoformat(item["date"])
        if today <= day <= today + HORIZON:
            days.setdefault(item["date"], []).append(
                {"kind": item["kind"], "name": item["name"]}
            )
    listed: list[Block] = []
    for text, items in sorted(days.items()):
        day = date.fromisoformat(text)
        listed.append(
            {
                "date": text,
                "items": items,
                "windows": [
                    {
                        "when": "evening-before",
                        "from": _at(
                            day - timedelta(days=1), routines.dinner_from, timezone
                        ).isoformat(),
                        "until": _at(day, time(0, 0), timezone).isoformat(),
                    },
                    {
                        "when": "same-morning",
                        "from": _at(day, time(0, 0), timezone).isoformat(),
                        "until": _at(day, routines.midday_from, timezone).isoformat(),
                    },
                ],
            }
        )
    result: Block = {
        "provenance": "real" if age <= FRESH else "stale",
        "source": "HVC",
        "retrievedAt": retrieved.astimezone(UTC).isoformat(),
        "freshUntil": (retrieved + FRESH).astimezone(UTC).isoformat(),
        "validUntil": (retrieved + VALID).astimezone(UTC).isoformat(),
        "coveredUntil": covered.isoformat(),
        "endsSoon": covered - today < ENDS_SOON,
        "days": listed,
        "stored": dict(record),
    }
    if last:
        result["lastRefresh"] = dict(last)
    return result


def stored_record(block: object) -> tuple[Block | None, Block | None]:
    """The stored record and last attempt of a snapshot block; ValueError when damaged."""
    if not isinstance(block, dict):
        raise ValueError("waste block")
    last = block.get("lastRefresh")
    if last is not None:
        if not isinstance(last, dict):
            raise ValueError("waste attempt")
        next_attempt(last)
    record = block.get("stored")
    if record is None:
        return None, last
    if not isinstance(record, dict):
        raise ValueError("waste record")
    for key in ("source", "homeKey", "retrievedAt", "coveredUntil"):
        if not isinstance(record.get(key), str):
            raise ValueError("waste record")
    datetime.fromisoformat(record["retrievedAt"])
    date.fromisoformat(record["coveredUntil"])
    collections = record.get("collections")
    if not isinstance(collections, list):
        raise ValueError("waste record")
    for item in collections:
        if (
            not isinstance(item, dict)
            or item.get("kind") not in waste.KINDS
            or not isinstance(item.get("name"), str)
        ):
            raise ValueError("waste record")
        date.fromisoformat(item["date"])
    return record, last
