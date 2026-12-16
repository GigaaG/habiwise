"""Explicit confirmation of the acquisition group inside the reservation transaction."""

import hashlib
import re
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from habiwise import (
    _event_cli,
    knmi_edr,
    knmi_notifications,
    knmi_refresh,
    observation_archive,
    observation_archive_cli,
)
from habiwise.event_collection import (
    ProviderEvent,
    WorkGroup,
    WorkItem,
    plan_groups,
    run_cycle,
    select_group,
)
from habiwise.observation_archive import ArchiveError, ObservationArchive
from habiwise.provider_refresh import AcquisitionFailure
from habiwise.weather_observations import WeatherObservation

TICK = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
POLICY = knmi_refresh.EVENT_POLICY
# The preview and the claim happen once the coalescing window has elapsed.
NOW = TICK + timedelta(minutes=3, seconds=40) + POLICY.coalesce
RECEIVED = NOW - POLICY.coalesce
GATE = knmi_refresh.POLICY
STEP = knmi_edr.HISTORY_STEP


def event(kind: str = "created", valid: datetime = TICK) -> ProviderEvent:
    name = f"{kind}-{valid:%d%H%M}"
    return ProviderEvent(
        knmi_notifications.SOURCE,
        hashlib.sha256(name.encode()).hexdigest(),
        kind,
        f"KMDS__OPER_P___10M_OBS_L2_{valid:%Y%m%d%H%M}.nc",
        valid - STEP,
        valid,
        None,
    )


def record(
    archive: ObservationArchive,
    *stations: str,
    kind: str = "created",
    valid: datetime = TICK,
    at: datetime = RECEIVED,
    parameters: tuple[str, ...] = ("ta", "ff"),
) -> None:
    archive.record_event(
        event(kind, valid), at, knmi_refresh.scopes(stations, parameters), POLICY
    )


def groups(archive: ObservationArchive, now: datetime = NOW) -> list[WorkGroup]:
    return plan_groups(archive.pending_work(POLICY.max_pending_work), now, POLICY)


def planned(archive: ObservationArchive, now: datetime = NOW) -> WorkGroup:
    """What the preview names: the group the normal rules select first."""
    streak = archive.priority_streak(knmi_refresh.SOURCE)
    return select_group(groups(archive, now), streak, POLICY, oldest=False)[0]


def durable_state(archive: ObservationArchive) -> dict[str, list[tuple[object, ...]]]:
    with closing(sqlite3.connect(archive.path)) as db:
        return {
            table: db.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()
            for table in (
                "notification_work",
                "notification_events",
                "collection_state",
                "refresh_sources",
            )
        }


@pytest.fixture
def archive(tmp_path: Path) -> ObservationArchive:
    store = ObservationArchive(tmp_path / "confirm.sqlite3")
    store.initialize()
    return store


@pytest.fixture
def two_groups(archive: ObservationArchive) -> ObservationArchive:
    """A is the older current group and B the newer one; priority serves A first."""
    record(archive, "A", at=RECEIVED - timedelta(minutes=2))
    record(archive, "B", valid=TICK - STEP)
    return archive


def test_a_confirmed_group_is_reserved_like_an_unconfirmed_one(
    archive: ObservationArchive, tmp_path: Path
) -> None:
    record(archive, "A")
    twin = ObservationArchive(tmp_path / "twin.sqlite3")
    twin.initialize()
    record(twin, "A")
    expected = planned(archive).fingerprint
    confirmed = archive.claim_work(
        NOW, POLICY, GATE, oldest=False, expected_group=expected
    )
    ordinary = twin.claim_work(NOW, POLICY, GATE, oldest=False)
    assert confirmed.decision == ordinary.decision == "reserved"
    assert confirmed.claim is not None and ordinary.claim is not None
    assert confirmed.claim.group.fingerprint == expected
    assert durable_state(archive) == durable_state(twin)


def test_the_fingerprint_is_deterministic_credential_free_and_short(
    archive: ObservationArchive,
) -> None:
    record(archive, "A")
    first = planned(archive).fingerprint
    assert first == planned(ObservationArchive(archive.path)).fingerprint
    assert len(first) == 16 and set(first) <= set("0123456789abcdef")


def item(valid: datetime = TICK, **changes: object) -> WorkItem:
    base = WorkItem(
        1, knmi_refresh.SOURCE, "A", ("ff", "ta"), valid, "pending", "publication",
        1, 0, NOW, NOW, 0, None,
    )  # fmt: skip
    return replace(base, **changes)  # type: ignore[arg-type]


def group_of(*items: WorkItem) -> WorkGroup:
    return WorkGroup(items, 0, NOW)


@pytest.mark.parametrize(
    "changed",
    [
        group_of(item(source="another source")),
        group_of(item(station_id="B")),
        group_of(item(parameters=("ta",))),
        group_of(item(motivation="recovery")),
        group_of(item(valid_at=TICK - STEP)),
        group_of(item(), item(TICK + STEP)),
        group_of(item(generation=2)),
    ],
    ids=[
        "provider",
        "station",
        "parameters",
        "origin",
        "interval",
        "membership",
        "generation",
    ],
)
def test_every_identifying_attribute_changes_the_fingerprint(
    changed: WorkGroup,
) -> None:
    assert changed.fingerprint != group_of(item()).fingerprint


def test_equivalent_provider_motivations_share_an_origin_and_a_fingerprint() -> None:
    publication = group_of(item(motivation="publication"))
    correction = group_of(item(motivation="correction"))
    assert publication.fingerprint == correction.fingerprint
    assert publication.fingerprint != group_of(item(motivation="recovery")).fingerprint
    assert (
        group_of(item(motivation="recovery")).fingerprint
        == group_of(item(motivation="reconciliation")).fingerprint
    )


def assert_refused(
    archive: ObservationArchive, expected: str, decision: str, now: datetime = NOW
) -> None:
    before = durable_state(archive)
    result = archive.claim_work(
        now, POLICY, GATE, oldest=False, expected_group=expected
    )
    assert result.claim is None and result.decision == decision
    assert durable_state(archive) == before


def test_another_eligible_group_never_replaces_the_confirmed_one(
    two_groups: ObservationArchive,
) -> None:
    first, second = groups(two_groups)
    assert planned(two_groups).fingerprint == first.fingerprint
    assert_refused(two_groups, second.fingerprint, "group-mismatch")
    claimed = two_groups.claim_work(
        NOW, POLICY, GATE, oldest=False, expected_group=first.fingerprint
    )
    assert claimed.claim is not None and claimed.claim.group.station_id == "A"


def test_a_different_parameter_set_for_the_same_station_is_refused(
    archive: ObservationArchive,
) -> None:
    record(archive, "A", at=RECEIVED - timedelta(minutes=2))
    record(archive, "A", kind="updated", parameters=("ta",))
    first, second = groups(archive)
    assert (first.station_id, second.station_id) == ("A", "A")
    assert first.parameters != second.parameters
    assert_refused(archive, second.fingerprint, "group-mismatch")


def test_a_correction_after_the_preview_makes_the_confirmation_stale(
    archive: ObservationArchive,
) -> None:
    record(archive, "A")
    stale = planned(archive).fingerprint
    record(archive, "A", kind="updated", at=NOW + timedelta(seconds=30))
    later = NOW + timedelta(minutes=2)
    assert planned(archive, later).fingerprint != stale
    assert_refused(archive, stale, "group-mismatch", later)


def test_changed_tick_membership_after_the_preview_is_refused(
    archive: ObservationArchive,
) -> None:
    record(archive, "A")
    stale = planned(archive).fingerprint
    record(archive, "A", valid=TICK - STEP, at=NOW + timedelta(seconds=30))
    later = NOW + timedelta(minutes=2)
    assert len(planned(archive, later).items) == 2
    assert_refused(archive, stale, "group-mismatch", later)


def test_a_newly_arrived_current_event_cannot_be_bypassed_by_an_older_confirmation(
    archive: ObservationArchive,
) -> None:
    old = TICK - timedelta(days=2)
    record(archive, "B", kind="updated", valid=old, at=NOW - timedelta(hours=6))
    older = planned(archive).fingerprint
    record(archive, "A", at=NOW + timedelta(seconds=10))
    later = NOW + timedelta(minutes=2)
    assert planned(archive, later).station_id == "A"
    assert_refused(archive, older, "group-mismatch", later)


def test_the_fairness_streak_decides_which_group_a_confirmation_must_name(
    archive: ObservationArchive,
) -> None:
    fair = replace(POLICY, priority_streak=1)
    old = TICK - timedelta(days=2)
    record(archive, "B", kind="updated", valid=old, at=NOW - timedelta(hours=6))
    record(archive, "A", at=RECEIVED - timedelta(seconds=30))
    record(archive, "C", valid=TICK - STEP)
    first = archive.claim_work(NOW, fair, GATE, oldest=False)
    assert first.claim is not None and first.claim.group.station_id == "A"
    archive.fail_work(first.claim, NOW, fair, GATE, AcquisitionFailure("unreadable"))
    later = NOW + timedelta(seconds=30)
    assert archive.priority_streak(knmi_refresh.SOURCE) == 1
    by_priority, by_fairness = (
        group.fingerprint
        for group in sorted(
            plan_groups(archive.pending_work(100), later, fair),
            key=lambda group: group.station_id,
            reverse=True,
        )
    )  # C is the priority group, B the longest-waiting one
    before = durable_state(archive)
    refused = archive.claim_work(
        later, fair, GATE, oldest=False, expected_group=by_priority
    )
    assert refused.decision == "group-mismatch"
    assert durable_state(archive) == before
    served = archive.claim_work(
        later, fair, GATE, oldest=False, expected_group=by_fairness
    )
    assert served.claim is not None and served.claim.group.station_id == "B"


def test_work_that_is_not_eligible_yet_is_unavailable_and_changes_nothing(
    archive: ObservationArchive,
) -> None:
    record(archive, "A")
    fingerprint = planned(archive, NOW + timedelta(minutes=2)).fingerprint
    early = TICK + timedelta(seconds=30)
    assert groups(archive, early) == []
    assert_refused(archive, fingerprint, "group-unavailable", early)


def test_an_empty_archive_is_unavailable_for_a_confirmation(
    archive: ObservationArchive,
) -> None:
    assert_refused(archive, "0" * 16, "group-unavailable")


def test_an_expired_or_taken_group_is_unavailable_for_a_second_process(
    archive: ObservationArchive,
) -> None:
    record(archive, "A")
    fingerprint = planned(archive).fingerprint
    other = ObservationArchive(archive.path)
    first = archive.claim_work(
        NOW, POLICY, GATE, oldest=False, expected_group=fingerprint
    )
    assert first.claim is not None
    second = other.claim_work(
        NOW + timedelta(seconds=1),
        POLICY,
        GATE,
        oldest=False,
        expected_group=fingerprint,
    )
    assert second.claim is None
    assert second.decision == "group-unavailable"


def test_two_planners_with_the_same_confirmation_reserve_the_group_once(
    archive: ObservationArchive,
) -> None:
    record(archive, "A")
    fingerprint = planned(archive).fingerprint
    results = [
        ObservationArchive(archive.path).claim_work(
            NOW, POLICY, GATE, oldest=False, expected_group=fingerprint
        )
        for _ in range(2)
    ]
    assert [result.decision for result in results] == ["reserved", "group-unavailable"]


def test_a_matching_group_still_obeys_the_shared_gate_and_holds(
    archive: ObservationArchive,
) -> None:
    record(archive, "A")
    fingerprint = planned(archive).fingerprint
    claimed = archive.claim_work(
        NOW, POLICY, GATE, oldest=False, expected_group=fingerprint
    )
    assert claimed.claim is not None
    archive.fail_work(
        claimed.claim,
        NOW,
        POLICY,
        GATE,
        AcquisitionFailure("rate-limited", source_wide=True),
    )
    later = NOW + timedelta(minutes=1)
    held = durable_state(archive)
    result = archive.claim_work(
        later, POLICY, GATE, oldest=False, expected_group=fingerprint
    )
    assert result.claim is None and result.decision == "rate-limited"
    assert durable_state(archive) == held


def test_a_matching_group_waits_for_source_spacing_without_changing_fairness(
    two_groups: ObservationArchive,
) -> None:
    _, second = groups(two_groups)
    first = two_groups.claim_work(NOW, POLICY, GATE, oldest=False)
    assert first.claim is not None
    two_groups.fail_work(
        first.claim, NOW, POLICY, GATE, AcquisitionFailure("unreadable")
    )
    soon = NOW + timedelta(seconds=1)
    before = durable_state(two_groups)
    spaced = two_groups.claim_work(
        soon, POLICY, GATE, oldest=False, expected_group=second.fingerprint
    )
    assert spaced.claim is None and spaced.decision == "spacing"
    assert durable_state(two_groups) == before


def test_a_rollback_leaves_the_confirmation_unconsumed(
    archive: ObservationArchive, monkeypatch: pytest.MonkeyPatch
) -> None:
    record(archive, "A")
    fingerprint = planned(archive).fingerprint
    before = durable_state(archive)
    monkeypatch.setattr(
        observation_archive,
        "_claim_source",
        Mock(side_effect=sqlite3.OperationalError("injected")),
    )
    with pytest.raises(ArchiveError):
        archive.claim_work(NOW, POLICY, GATE, oldest=False, expected_group=fingerprint)
    assert durable_state(archive) == before
    monkeypatch.undo()
    assert (
        archive.claim_work(
            NOW, POLICY, GATE, oldest=False, expected_group=fingerprint
        ).decision
        == "reserved"
    )


def test_the_cycle_asks_for_one_confirmed_request_only() -> None:
    with pytest.raises(ValueError, match="exactly one"):
        run_cycle(
            Mock(),
            POLICY,
            GATE,
            Mock(),
            Mock(),
            sleep=Mock(),
            budget=2,
            expected_group="0" * 16,
        )


DATABASE = "--database"


@pytest.fixture
def cli(archive: ObservationArchive, monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Run process-knmi at a fixed time with a fake provider and a configured key."""
    monkeypatch.setattr(_event_cli, "_utc_now", lambda: NOW)
    monkeypatch.setenv(knmi_edr.API_KEY_ENV, "dummy-edr-key-for-confirmation")
    fetch = Mock(side_effect=AssertionError("unexpected provider request"))
    monkeypatch.setattr(knmi_edr, "fetch_ticks", fetch)
    return fetch


def process(archive: ObservationArchive, *arguments: str) -> int:
    return observation_archive_cli.main(
        [DATABASE, str(archive.path), "process-knmi", *arguments]
    )


def preview_group_id(
    archive: ObservationArchive, capsys: pytest.CaptureFixture[str]
) -> str:
    assert process(archive) == 0
    match = re.search(
        r"^Planned request 1 .* group ([0-9a-f]{16})$", capsys.readouterr().out, re.M
    )
    assert match is not None
    return match[1]


def provider_response(archive: ObservationArchive) -> knmi_edr.StationObservations:
    (item,) = archive.pending_work(10)
    station = knmi_refresh.scopes([item.station_id], item.parameters)[0].station
    readings = tuple(
        WeatherObservation(station, knmi_refresh.PARAMETERS[name], 1.0, TICK, NOW)
        for name in item.parameters
    )
    return knmi_edr.StationObservations(station, None, NOW, readings, (), 1, (TICK,))


def test_the_operator_flow_previews_confirms_and_requests_exactly_once(
    archive: ObservationArchive, cli: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    record(archive, "A")
    group = preview_group_id(archive, capsys)
    assert group == planned(archive).fingerprint
    cli.side_effect = [provider_response(archive)]
    assert (
        process(archive, "--execute", "--max-requests", "1", "--expect-group", group)
        == 0
    )
    output = capsys.readouterr().out
    assert "Provider requests 1" in output and cli.call_count == 1


def test_a_stale_confirmation_makes_no_request_and_changes_nothing(
    archive: ObservationArchive, cli: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    record(archive, "A")
    stale = preview_group_id(archive, capsys)
    record(archive, "A", valid=TICK - STEP)
    before = durable_state(archive)
    result = process(
        archive, "--execute", "--max-requests", "1", "--expect-group", stale
    )
    output = capsys.readouterr().out
    assert result == 1 and cli.call_count == 0
    assert "Provider requests 0" in output and "Confirmation refused" in output
    assert "Run the preview again" in output
    assert durable_state(archive) == before


def test_a_confirmation_for_nothing_eligible_is_reported_safely(
    archive: ObservationArchive, cli: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    before = durable_state(archive)
    assert (
        process(archive, "--execute", "--max-requests", "1", "--expect-group", "0" * 16)
        == 1
    )
    output = capsys.readouterr().out
    assert "Confirmation refused: no work is eligible now" in output
    assert cli.call_count == 0 and durable_state(archive) == before


@pytest.mark.parametrize(
    "arguments",
    [
        ("--expect-group", "0" * 16),
        ("--execute", "--max-requests", "2", "--expect-group", "0" * 16),
        ("--max-requests", "1", "--expect-group", "0" * 16),
    ],
)
def test_a_confirmation_needs_execution_of_exactly_one_request(
    archive: ObservationArchive,
    cli: Mock,
    capsys: pytest.CaptureFixture[str],
    arguments: tuple[str, ...],
) -> None:
    assert process(archive, *arguments) == 2
    assert "together with --execute and --max-requests 1" in capsys.readouterr().err
    assert cli.call_count == 0


@pytest.mark.parametrize(
    "value", ["", "xyz", "G" * 16, "0" * 15, "0" * 17, "0123456789ABCDEF"]
)
def test_a_malformed_group_id_is_rejected_by_the_parser_with_fixed_text(
    archive: ObservationArchive,
    cli: Mock,
    capsys: pytest.CaptureFixture[str],
    value: str,
) -> None:
    with pytest.raises(SystemExit) as stop:
        process(archive, "--execute", "--max-requests", "1", "--expect-group", value)
    error = capsys.readouterr().err
    assert stop.value.code == 2 and "Invalid group ID for --expect-group." in error
    assert cli.call_count == 0 and (value not in error or value == "")


def test_an_unconfirmed_execution_behaves_exactly_as_before(
    archive: ObservationArchive, cli: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    record(archive, "A")
    cli.side_effect = [provider_response(archive)]
    assert process(archive, "--execute", "--max-requests", "1") == 0
    assert "Provider requests 1" in capsys.readouterr().out


def logical_dump(path: Path) -> list[str]:
    with closing(sqlite3.connect(path)) as db:
        return list(db.iterdump())


def stored_bytes(path: Path) -> dict[str, bytes]:
    """The database and its write-ahead log; the shared-memory index is not content."""
    return {
        suffix: Path(f"{path}{suffix}").read_bytes()
        for suffix in ("", "-wal")
        if Path(f"{path}{suffix}").exists()
    }


def with_expired_terminal_rows(archive: ObservationArchive) -> int:
    """Add settled events and finished work far beyond retention; return the count."""
    old = NOW - timedelta(days=30)
    for index in range(3):
        valid = old - STEP * index
        record(archive, "Z", valid=valid, at=valid + timedelta(seconds=30))
    with closing(sqlite3.connect(archive.path)) as db:
        db.execute(
            "UPDATE notification_work SET state = 'completed', "
            "settled_generation = generation, finished_at = ? "
            "WHERE valid_at < ?",
            (
                old.isoformat().replace("+00:00", "Z"),
                TICK.isoformat().replace("+00:00", "Z"),
            ),
        )
        db.commit()
    return len(archive.pending_work(1000))


@pytest.mark.parametrize(
    "wrong",
    ["0000000000000000", "ffffffffffffffff"],
    ids=["unknown-group", "other-group"],
)
def test_a_refused_confirmation_performs_no_housekeeping(
    archive: ObservationArchive,
    cli: Mock,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    wrong: str,
) -> None:
    record(archive, "A")
    with_expired_terminal_rows(archive)
    twin = tmp_path / "twin.sqlite3"
    twin.write_bytes(archive.path.read_bytes())
    # The fixture is meaningful: an ordinary cycle would delete the expired rows.
    assert ObservationArchive(twin).prune_notifications(NOW, POLICY) > 0
    before_dump, before_bytes = logical_dump(archive.path), stored_bytes(archive.path)

    result = process(
        archive, "--execute", "--max-requests", "1", "--expect-group", wrong
    )

    output = capsys.readouterr().out
    assert result == 1 and cli.call_count == 0
    assert "Provider requests 0" in output and "Pruned records 0" in output
    assert logical_dump(archive.path) == before_dump
    assert stored_bytes(archive.path) == before_bytes


def test_a_confirmation_with_nothing_eligible_performs_no_housekeeping(
    archive: ObservationArchive, cli: Mock, tmp_path: Path
) -> None:
    with_expired_terminal_rows(archive)
    before_dump, before_bytes = logical_dump(archive.path), stored_bytes(archive.path)

    result = process(
        archive, "--execute", "--max-requests", "1", "--expect-group", "0" * 16
    )

    assert result == 1 and cli.call_count == 0
    assert logical_dump(archive.path) == before_dump
    assert stored_bytes(archive.path) == before_bytes


def test_an_unconfirmed_cycle_still_prunes_expired_rows(
    archive: ObservationArchive, cli: Mock
) -> None:
    with_expired_terminal_rows(archive)
    before = len(logical_dump(archive.path))

    assert process(archive, "--execute", "--max-requests", "1") == 0
    assert len(logical_dump(archive.path)) < before
