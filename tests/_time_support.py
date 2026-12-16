"""Shared fakes for the clock-trust tests: clocks, guards, events and snapshots."""

import hashlib
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from habiwise import _time_cli, knmi_edr, knmi_notifications, knmi_refresh
from habiwise.event_collection import ProviderEvent
from habiwise.observation_archive import FUTURE_MARGIN, ObservationArchive
from habiwise.time_integrity import Evidence, SyncEvidence, TimeGuard

T0 = datetime(2026, 12, 15, 15, 3, tzinfo=UTC)
TICK = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
STEP = knmi_edr.HISTORY_STEP
EVENTS = knmi_refresh.EVENT_POLICY
RECOVERY = knmi_refresh.RECOVERY_POLICY
SOURCE = knmi_notifications.SOURCE
SELECTION = ["--station", "A", "--parameters", "ta"]

# Every table a clock-dependent write can change.
TABLES = (
    "stations",
    "station_retrievals",
    "observations",
    "observation_retrievals",
    "historical_imports",
    "refresh_sources",
    "refresh_scopes",
    "notification_sessions",
    "notification_events",
    "notification_work",
    "notification_event_work",
    "recovery_scopes",
    "collection_state",
)


@dataclass
class Clocks:
    """A wall clock and a monotonic clock that tests move independently."""

    wall: datetime = T0
    mono: float = 5000.0
    sync: SyncEvidence = SyncEvidence.UNKNOWN
    probes: list[SyncEvidence] = field(default_factory=list)

    def run(self, seconds: float) -> None:
        """Real time passes: both clocks advance."""
        self.wall += timedelta(seconds=seconds)
        self.mono += seconds

    def step(self, delta: timedelta) -> None:
        """The wall clock is set, with no elapsed monotonic time."""
        self.wall += delta

    def probe(self) -> SyncEvidence:
        self.probes.append(self.sync)
        return self.sync

    def guard(
        self,
        evidence: Evidence = Evidence(),
        *,
        attested: bool = False,
    ) -> TimeGuard:
        return TimeGuard(
            wall=lambda: self.wall,
            monotonic=lambda: self.mono,
            probe=self.probe,
            evidence=evidence,
            attested=attested,
        )

    def install(self) -> None:
        """Make the command boundary read these clocks, as a new process would."""

        def factory(archive: ObservationArchive, attested: bool) -> TimeGuard:
            return self.guard(
                archive.time_evidence(self.wall, FUTURE_MARGIN), attested=attested
            )

        _time_cli.use_guard_factory(factory)


def event(valid: datetime, kind: str = "created") -> ProviderEvent:
    name = f"{kind}-{valid:%Y%m%d%H%M}"
    return ProviderEvent(
        SOURCE,
        hashlib.sha256(name.encode()).hexdigest(),
        kind,
        f"KMDS__OPER_P___10M_OBS_L2_{valid:%Y%m%d%H%M}.nc",
        valid - STEP,
        valid,
        None,
    )


def snapshot(path: Path) -> dict[str, list[tuple[object, ...]]]:
    """Every row of every table, for logical equality before and after."""
    with closing(sqlite3.connect(path)) as db:
        return {
            table: db.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()
            for table in TABLES
        }


def cursor(path: Path) -> datetime:
    with closing(sqlite3.connect(path)) as db:
        (value,) = db.execute("SELECT scan_cursor FROM recovery_scopes").fetchone()
    return datetime.fromisoformat(value)


def execute(path: Path, sql: str, *parameters: object) -> None:
    """Change an archive behind the library's back, as another process would."""
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(sql, parameters)
