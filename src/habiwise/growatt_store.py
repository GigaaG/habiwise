"""Local SQLite store for measured Growatt production, and the fetch policy.

The store keeps what the plant produced: one energy value per day and the five
minute power curve per day. It never holds the token. Finished days are fetched
once and kept; today is refreshed at most every five minutes. After a provider
error the store records when asking may resume and refuses to make requests until
then. A file from another version is refused and left untouched.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from habiwise.growatt import (
    MAX_ENERGY_DAYS_PER_REQUEST,
    GrowattClient,
    GrowattUnavailable,
)

SCHEMA_VERSION = 1
DEFAULT_PATH = Path("growatt.local.sqlite")
MIN_REFRESH = timedelta(minutes=5)
BLOCK_RATE_LIMITED = timedelta(hours=1)
BLOCK_API_ERROR = timedelta(hours=1)
MAX_DAYS = 14

_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE energy (day TEXT PRIMARY KEY, kwh REAL NOT NULL, fetched_at TEXT NOT NULL);
CREATE TABLE power (
    day TEXT NOT NULL, at TEXT NOT NULL, watts REAL NOT NULL,
    PRIMARY KEY (day, at)
);
CREATE TABLE power_days (
    day TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, points INTEGER NOT NULL
);
"""


class StoreError(Exception):
    """The store cannot be used; the message is fixed text."""


@dataclass(frozen=True)
class FetchReport:
    requests: int
    energy_days: int
    power_days: int
    skipped: str | None = None
    stopped: GrowattUnavailable | None = None
    blocked_until: datetime | None = None


@contextmanager
def _open(path: Path, *, create: bool) -> Iterator[sqlite3.Connection]:
    exists = path.exists()
    if not exists and not create:
        raise StoreError("There is no measured production stored yet. Run fetch first.")
    try:
        with closing(sqlite3.connect(path)) as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if not exists or (version == 0 and not _has_tables(connection)):
                connection.executescript(_SCHEMA)
                connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                connection.commit()
            elif version != SCHEMA_VERSION:
                raise StoreError(
                    "The measured-production file is from another version. "
                    "It was left unchanged; use another --store path."
                )
            yield connection
    except sqlite3.DatabaseError:
        raise StoreError(
            "The measured-production file cannot be read. It was left unchanged."
        ) from None


def _has_tables(connection: sqlite3.Connection) -> bool:
    return bool(connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone())


def _meta(connection: sqlite3.Connection, key: str) -> str | None:
    row = connection.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def _set_meta(connection: sqlite3.Connection, key: str, value: str | None) -> None:
    if value is None:
        connection.execute("DELETE FROM meta WHERE key = ?", (key,))
    else:
        connection.execute(
            "INSERT INTO meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = ?",
            (key, value, value),
        )


def _stamp(instant: datetime) -> str:
    return instant.astimezone(UTC).isoformat(timespec="seconds")


def fetch(
    client: GrowattClient,
    path: Path,
    now: datetime,
    timezone: ZoneInfo,
    *,
    days: int = 3,
    plant_id: str | None = None,
) -> FetchReport:
    """Store recent production. Stops at the first error and never retries."""
    if not 1 <= days <= MAX_DAYS:
        raise ValueError("days is out of range")
    today = now.astimezone(timezone).date()
    first = today - timedelta(days=days - 1)
    with _open(path, create=True) as db:
        until = _meta(db, "blocked_until")
        if until and datetime.fromisoformat(until) > now:
            return FetchReport(
                0, 0, 0, skipped="blocked", blocked_until=datetime.fromisoformat(until)
            )
        last = _meta(db, "last_request_at")
        if last and now - datetime.fromisoformat(last) < MIN_REFRESH:
            return FetchReport(0, 0, 0, skipped="recent")
        energy_days = power_days = 0
        try:
            plant = _plant(db, client, plant_id, now)
            _set_meta(db, "last_request_at", _stamp(now))
            db.commit()
            for start in range(0, days, MAX_ENERGY_DAYS_PER_REQUEST):
                chunk_first = first + timedelta(days=start)
                chunk_last = min(
                    today, chunk_first + timedelta(days=MAX_ENERGY_DAYS_PER_REQUEST - 1)
                )
                wanted = {
                    chunk_first + timedelta(days=i)
                    for i in range((chunk_last - chunk_first).days + 1)
                }
                for row in client.energy(plant, chunk_first, chunk_last):
                    if row.day in wanted:
                        db.execute(
                            "INSERT INTO energy VALUES (?, ?, ?) ON CONFLICT(day) "
                            "DO UPDATE SET kwh = ?, fetched_at = ?",
                            (
                                row.day.isoformat(),
                                row.kwh,
                                _stamp(now),
                                row.kwh,
                                _stamp(now),
                            ),
                        )
                        energy_days += 1
                db.commit()
            for offset in range(days):
                day = first + timedelta(days=offset)
                if not _needs_power(db, day, today, timezone):
                    continue
                points = client.power(plant, day)
                db.execute("DELETE FROM power WHERE day = ?", (day.isoformat(),))
                db.executemany(
                    "INSERT INTO power VALUES (?, ?, ?)",
                    [
                        (day.isoformat(), p.at.strftime("%H:%M"), p.watts)
                        for p in points
                    ],
                )
                db.execute(
                    "INSERT INTO power_days VALUES (?, ?, ?) ON CONFLICT(day) "
                    "DO UPDATE SET fetched_at = ?, points = ?",
                    (
                        day.isoformat(),
                        _stamp(now),
                        len(points),
                        _stamp(now),
                        len(points),
                    ),
                )
                db.commit()
                power_days += 1
        except GrowattUnavailable as error:
            blocked = _block(db, error, now)
            db.commit()
            return FetchReport(
                client.requests,
                energy_days,
                power_days,
                stopped=error,
                blocked_until=blocked,
            )
        return FetchReport(client.requests, energy_days, power_days)


def _plant(
    db: sqlite3.Connection, client: GrowattClient, wanted: str | None, now: datetime
) -> str:
    stored = _meta(db, "plant_id")
    if stored and (wanted is None or wanted == stored):
        return stored
    if stored and wanted:
        raise StoreError(
            "This file belongs to another plant. Use another --store path."
        )
    plants = client.plants()
    if wanted:
        if wanted not in {p.plant_id for p in plants}:
            raise GrowattUnavailable("plant-unknown")
        chosen = wanted
    elif len(plants) == 1:
        chosen = plants[0].plant_id
    else:
        raise GrowattUnavailable("plant-choice" if plants else "plant-none")
    _set_meta(db, "plant_id", chosen)
    return chosen


def _needs_power(
    db: sqlite3.Connection, day: date, today: date, timezone: ZoneInfo
) -> bool:
    row = db.execute(
        "SELECT fetched_at FROM power_days WHERE day = ?", (day.isoformat(),)
    ).fetchone()
    if row is None:
        return True
    if day == today:
        return True  # the last fetch is at least five minutes old (checked above)
    fetched = datetime.fromisoformat(row[0]).astimezone(timezone).date()
    return fetched <= day  # fetched before the day was over: fetch the rest once


def _block(
    db: sqlite3.Connection, error: GrowattUnavailable, now: datetime
) -> datetime | None:
    if error.reason == "rate-limited":
        wait = error.retry_after
        if isinstance(wait, datetime):
            until = wait
        elif isinstance(wait, timedelta):
            until = now + max(wait, BLOCK_RATE_LIMITED)
        else:
            until = now + BLOCK_RATE_LIMITED
    elif error.reason == "api-error":
        until = now + BLOCK_API_ERROR
    else:
        return None
    _set_meta(db, "blocked_until", _stamp(until))
    return until


# -- reading --------------------------------------------------------------------


@dataclass(frozen=True)
class Stored:
    energy_kwh: dict[date, float]
    power_w: dict[date, dict[time, float]]
    fetched_at: dict[date, datetime]


def read(path: Path) -> Stored:
    with _open(path, create=False) as db:
        energy = {
            date.fromisoformat(d): kwh
            for d, kwh in db.execute("SELECT day, kwh FROM energy")
        }
        power: dict[date, dict[time, float]] = {}
        for d, at, watts in db.execute("SELECT day, at, watts FROM power"):
            power.setdefault(date.fromisoformat(d), {})[time.fromisoformat(at)] = watts
        fetched = {
            date.fromisoformat(d): datetime.fromisoformat(f)
            for d, f in db.execute("SELECT day, fetched_at FROM power_days")
        }
    return Stored(energy, power, fetched)


def measured_wh(
    stored: Stored, start: datetime, end: datetime, timezone: ZoneInfo
) -> float | None:
    """Energy in Wh over one local hour from five-minute means, or None.

    Each reading stands for the five minutes it is stamped on. An hour with fewer
    than ten of its twelve readings, or on a day whose curve was never stored, is
    unknown rather than low.
    """
    local = start.astimezone(timezone)
    day = local.date()
    if day not in stored.fetched_at or (end - start) != timedelta(hours=1):
        return None
    midnight = datetime.combine(day, time(0), timezone)
    if (
        midnight.utcoffset()
        != datetime.combine(day, time(23, 59), timezone).utcoffset()
    ):
        return None  # a clock change makes a clock-time curve ambiguous
    curve = stored.power_w.get(day, {})
    values = [watts for at, watts in curve.items() if local.hour == at.hour]
    if len(values) < 10:
        return None
    return sum(values) * 5 / 60 * (12 / len(values))
