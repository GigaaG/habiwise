"""Remediation of the archive shape that a forward clock error left behind.

A clock 30 days ahead made the planner scan into the future, advance the cursor
there and admit recovery work for ticks that had not happened. After the clock
was corrected, the guard read those locally generated ticks as provider claims
and refused the explicit repair. These tests rebuild that archive through the
real planner and prove the bounded, explicit and non-destructive remediation.
"""

import dataclasses
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from _time_support import (
    EVENTS,
    RECOVERY,
    SELECTION,
    SOURCE,
    T0,
    TICK,
    Clocks,
    cursor,
    event,
    snapshot,
)
from test_time_integrity_commands import REFUSED, SYNC, admit, main

from habiwise import knmi_refresh
from habiwise.observation_archive import FUTURE_MARGIN, ObservationArchive

DAYS_30 = timedelta(days=30)
ELEVEN = dataclasses.replace(RECOVERY, admit_limit=11)


def poisoned(database: Path) -> ObservationArchive:
    """The original failure: honest progress, then a planner on a clock 30 days ahead.

    The defect predates the guard, so the planner runs without one, as library
    code does. A genuine provider event and its work are recorded first.
    """
    archive = ObservationArchive(database)
    archive.initialize()
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    archive.record_event(event(TICK), T0 - timedelta(minutes=5), (scope,), EVENTS)
    archive.plan_recovery(
        [scope],
        T0,
        ELEVEN,
        EVENTS,
        session=SOURCE,
        since=T0 - timedelta(days=2),
        admit=True,
    )
    archive.plan_recovery(
        [scope], T0 + DAYS_30, ELEVEN, EVENTS, session=SOURCE, admit=True
    )
    return archive


def future_rows(database: Path, now: datetime) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(database)) as db:
        return db.execute(
            "SELECT id, valid_at, state, motivation, generation, attempts,"
            " created_at, pending_since, due_at FROM notification_work"
            " WHERE valid_at > ? ORDER BY valid_at",
            ((now + FUTURE_MARGIN).isoformat(),),
        ).fetchall()


def corrected(clocks: Clocks) -> None:
    """The clock is right again an hour after the honest progress."""
    clocks.wall = T0 + timedelta(hours=1)
    clocks.sync = SYNC


def test_the_rebuilt_archive_has_the_reported_shape(
    clocks: Clocks, database: Path
) -> None:
    poisoned(database)
    rows = future_rows(database, T0 + timedelta(hours=1))
    assert len(rows) == 11, "eleven future recovery work rows"
    assert all(row[3] == "recovery" and row[5] == 0 for row in rows)
    assert cursor(database) > T0 + timedelta(days=20), "the cursor ran ahead"


def test_locally_generated_ticks_are_not_provider_claims(
    clocks: Clocks, database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    poisoned(database)
    corrected(clocks)
    assert main(database, "time-status") == 0
    output = capsys.readouterr().out
    assert "earlier than data the provider published" not in output
    assert "Latest provider observation time  2026-12-15" in output
    assert "scan progress ahead of the clock" in output


def test_a_genuine_provider_event_from_the_future_still_outvotes_the_clock(
    clocks: Clocks, database: Path
) -> None:
    archive = poisoned(database)
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    archive.record_event(event(T0 + timedelta(days=3, minutes=7)), T0, (scope,), EVENTS)
    corrected(clocks)
    before = snapshot(database)
    assert (
        main(database, "recover-knmi", *SELECTION, "--admit", "--repair-future-cursor")
        == REFUSED
    )
    assert snapshot(database) == before, "the guard was not weakened for provider data"


def test_provider_work_rows_keep_counting_as_provider_evidence(
    clocks: Clocks, database: Path
) -> None:
    """A published or corrected work row, or one linked to an event, is a claim."""
    archive = poisoned(database)
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    archive.record_event(event(T0 + timedelta(days=3)), T0, (scope,), EVENTS)
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("DELETE FROM notification_events")  # as if retention pruned it
    corrected(clocks)
    evidence = archive.time_evidence(clocks.wall, FUTURE_MARGIN)
    assert evidence.provider_time is not None
    assert evidence.provider_time >= T0 + timedelta(days=3)


def test_a_held_scope_is_not_admitted_and_nothing_changes(
    clocks: Clocks, database: Path
) -> None:
    poisoned(database)
    corrected(clocks)
    before = snapshot(database)
    assert admit(database) == REFUSED
    assert snapshot(database) == before


def test_the_repair_restores_the_scope_and_keeps_every_row_and_obligation(
    clocks: Clocks, database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    archive = poisoned(database)
    corrected(clocks)
    now = clocks.wall
    rows_before = future_rows(database, now)
    before = snapshot(database)
    unresolved_before = before["recovery_scopes"][0][5:7]
    capsys.readouterr()
    assert (
        main(database, "recover-knmi", *SELECTION, "--admit", "--repair-future-cursor")
        == 0
    )
    output = capsys.readouterr().out
    assert "Restamped 11 pending recovery rows" in output
    assert "No row, tick or observation was removed" in output
    after = snapshot(database)
    # Nothing that records the provider or observations changed.
    for table in (
        "observations",
        "observation_retrievals",
        "notification_events",
        "notification_event_work",
        "historical_imports",
        "stations",
    ):
        assert after[table] == before[table], table
    # The same eleven rows, ticks and generations: only local planning times moved.
    rows_after = future_rows(database, now)
    assert [row[:6] for row in rows_after] == [row[:6] for row in rows_before]
    assert all(
        str(row[6]) <= str(row[1]) and str(row[7]) <= str(row[1]) for row in rows_after
    )
    assert all(
        datetime.fromisoformat(str(value)) <= now + FUTURE_MARGIN
        for row in rows_after
        for value in row[6:]
    )
    # The genuine provider event's work is untouched.
    publication = [row for row in after["notification_work"] if row[6] == "publication"]
    assert publication == [
        row for row in before["notification_work"] if row[6] == "publication"
    ]
    # Progress is honest: the scan pointer is back at the start of claimed coverage,
    # and the recorded unresolved range stays visible for an explicit decision.
    assert cursor(database) <= now
    assert after["recovery_scopes"][0][5:7] == unresolved_before
    assert archive.pending_work(1000)
    assert (
        snapshot(database)["recovery_scopes"][0][3] == before["recovery_scopes"][0][3]
    )


def test_the_repaired_scope_resumes_normal_admission_and_work_is_not_acquired_early(
    clocks: Clocks, database: Path
) -> None:
    archive = poisoned(database)
    corrected(clocks)
    now = clocks.wall
    assert (
        main(database, "recover-knmi", *SELECTION, "--admit", "--repair-future-cursor")
        == 0
    )
    clocks.run(60)
    assert admit(database) == 0, "ordinary admission is available again"
    # No future tick is eligible: a claim at the real present finds only real ticks.
    from habiwise.event_collection import plan_groups

    items = archive.pending_work(1000)
    groups = plan_groups(items, clocks.wall, EVENTS)
    assert all(group.last <= clocks.wall for group in groups)
    assert {item.condition(clocks.wall) for item in items if item.valid_at > now} <= {
        "future"
    }
    # Ticks that were genuinely missing in the honest past got work as usual.
    assert any(item.valid_at <= now for item in items)
    with closing(sqlite3.connect(database)) as db:
        duplicates = db.execute(
            "SELECT COUNT(*) FROM (SELECT 1 FROM notification_work"
            " GROUP BY source, station_id, parameters, valid_at HAVING COUNT(*) > 1)"
        ).fetchone()
    assert duplicates == (0,)


def test_the_poisoned_ticks_become_ordinary_work_when_their_time_arrives(
    clocks: Clocks, database: Path
) -> None:
    archive = poisoned(database)
    corrected(clocks)
    ids = {int(str(row[0])) for row in future_rows(database, clocks.wall)}
    assert (
        main(database, "recover-knmi", *SELECTION, "--admit", "--repair-future-cursor")
        == 0
    )
    clocks.step(DAYS_30 - timedelta(hours=1))  # real time reaches the ticks
    clocks.run(600)
    assert admit(database) == 0
    after = {item.id: item for item in archive.pending_work(5000)}
    assert ids <= set(after), "the same rows, not duplicates"
    assert all(after[i].generation == 1 and after[i].attempts == 0 for i in ids)


def test_repair_still_needs_positive_synchronization_evidence(
    clocks: Clocks, database: Path
) -> None:
    poisoned(database)
    corrected(clocks)
    clocks.sync = clocks.sync.UNKNOWN
    before = snapshot(database)
    assert (
        main(database, "recover-knmi", *SELECTION, "--admit", "--repair-future-cursor")
        == REFUSED
    )
    assert snapshot(database) == before
    assert (
        main(
            database,
            "recover-knmi",
            *SELECTION,
            "--admit",
            "--repair-future-cursor",
            trust=True,
        )
        == REFUSED
    ), "attestation is not evidence"


def test_rows_with_history_are_never_restamped(clocks: Clocks, database: Path) -> None:
    """Only pending, never-attempted, unclaimed recovery rows without an event link."""
    archive = poisoned(database)
    corrected(clocks)
    with closing(sqlite3.connect(database)) as db, db:
        first, second = db.execute(
            "SELECT id FROM notification_work WHERE valid_at > ? ORDER BY valid_at LIMIT 2",
            ((clocks.wall + FUTURE_MARGIN).isoformat(),),
        ).fetchall()
        db.execute("UPDATE notification_work SET attempts = 1 WHERE id = ?", first)
        db.execute(
            "UPDATE notification_work SET claimed_at = created_at WHERE id = ?", second
        )
        kept = db.execute(
            "SELECT id, created_at, pending_since, due_at FROM notification_work"
            " WHERE id IN (?, ?) ORDER BY id",
            (first[0], second[0]),
        ).fetchall()
    # Their own future stamps still contradict a corrected clock, so the guard
    # (correctly) keeps refusing: recorded attempts are a different problem.
    status = main(
        database, "recover-knmi", *SELECTION, "--admit", "--repair-future-cursor"
    )
    with closing(sqlite3.connect(database)) as db:
        now_rows = db.execute(
            "SELECT id, created_at, pending_since, due_at FROM notification_work"
            " WHERE id IN (?, ?) ORDER BY id",
            (first[0], second[0]),
        ).fetchall()
    assert now_rows == kept
    assert status in (0, REFUSED)
    assert archive.pending_work(1000)
