"""Clock trust at the command boundary, and why the archive layer needs it."""

import hashlib
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from habiwise import (
    _time_cli,
    knmi_edr,
    knmi_notifications,
    knmi_refresh,
    observation_archive_cli,
    time_integrity,
)
from habiwise.event_collection import (
    ProviderEvent,
    TickAcquisition,
    assess,
    run_cycle,
)
from habiwise.observation_archive import ObservationArchive
from habiwise.provider_refresh import AcquisitionFailure
from habiwise.time_integrity import Operation, SyncEvidence, TimeGuard
from habiwise.weather_observations import WeatherObservation

T0 = datetime(2026, 12, 15, 15, 3, tzinfo=UTC)
TICK = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
STEP = knmi_edr.HISTORY_STEP
EVENTS = knmi_refresh.EVENT_POLICY
RECOVERY = knmi_refresh.RECOVERY_POLICY
SOURCE = knmi_notifications.SOURCE
SELECTION = ["--station", "A", "--parameters", "ta"]
DAYS_30 = timedelta(days=30)


class Clocks:
    def __init__(self, wall: datetime = T0) -> None:
        self.wall, self.mono = wall, 5000.0
        self.sync = SyncEvidence.UNKNOWN

    def run(self, seconds: float) -> None:
        self.wall += timedelta(seconds=seconds)
        self.mono += seconds

    def step(self, delta: timedelta) -> None:
        self.wall += delta


@pytest.fixture
def clocks(monkeypatch: pytest.MonkeyPatch) -> Clocks:
    """Each command reads these clocks, as a new process would."""
    fake = Clocks()

    def factory(archive: ObservationArchive, override: bool) -> TimeGuard:
        return TimeGuard(
            wall=lambda: fake.wall,
            monotonic=lambda: fake.mono,
            probe=lambda: fake.sync,
            evidence=archive.time_evidence(fake.wall, STEP),
            override=override,
        )

    _time_cli.use_guard_factory(factory)
    monkeypatch.setattr(
        "time.sleep", lambda seconds: fake.run(seconds)
    )  # waits advance both clocks
    return fake


@pytest.fixture
def database(tmp_path: Path) -> Path:
    return tmp_path / "time.sqlite3"


@pytest.fixture
def providers(monkeypatch: pytest.MonkeyPatch) -> dict[str, Mock]:
    """Provider access that fails the test unless it is replaced."""
    guards = {
        "mqtt": Mock(side_effect=AssertionError("unexpected MQTT connection")),
        "edr": Mock(side_effect=AssertionError("unexpected EDR request")),
    }
    monkeypatch.setattr(knmi_notifications, "collect", guards["mqtt"])
    monkeypatch.setattr(knmi_edr, "fetch_ticks", guards["edr"])
    monkeypatch.setenv(knmi_edr.API_KEY_ENV, "dummy-edr-key-for-time-tests")
    monkeypatch.setenv(knmi_notifications.API_KEY_ENV, "dummy-notification-key")
    return guards


def main(database: Path, *arguments: str) -> int:
    return observation_archive_cli.main(["--database", str(database), *arguments])


def admit(database: Path, *extra: str, selection: list[str] | None = None) -> int:
    return main(database, "recover-knmi", *(selection or SELECTION), "--admit", *extra)


def state(path: Path) -> dict[str, list[tuple[object, ...]]]:
    tables = (
        "recovery_scopes",
        "notification_work",
        "notification_events",
        "notification_sessions",
        "refresh_sources",
        "collection_state",
    )
    with closing(sqlite3.connect(path)) as db:
        return {
            table: db.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()
            for table in tables
        }


def cursor(path: Path) -> datetime:
    with closing(sqlite3.connect(path)) as db:
        (value,) = db.execute("SELECT scan_cursor FROM recovery_scopes").fetchone()
    return datetime.fromisoformat(value)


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


# The defect: the archive layer trusts the instant it is given.


def test_the_archive_layer_alone_follows_a_forward_jump_into_the_future(
    database: Path,
) -> None:
    """Characterizes the defect that the command boundary now prevents."""
    archive = ObservationArchive(database)
    archive.initialize()
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    since = T0 - timedelta(days=2)
    archive.plan_recovery(
        [scope], T0, RECOVERY, EVENTS, session=SOURCE, since=since, admit=True
    )
    honest = cursor(database)
    assert honest <= T0
    jumped = T0 + DAYS_30
    plan = archive.plan_recovery([scope], jumped, RECOVERY, EVENTS, admit=True)
    (result,) = plan.scopes
    assert cursor(database) > T0 + timedelta(days=5), "the cursor ran into the future"
    assert result.unresolved is not None, "valid ticks were declared unresolved"
    assert result.new > 0, "work was admitted for ticks that had not happened"
    # A later correction cannot undo it: the cursor stays ahead of real time.
    archive.plan_recovery(
        [scope], T0 + timedelta(hours=1), RECOVERY, EVENTS, admit=True
    )
    assert cursor(database) > T0 + timedelta(days=5)
    # Nothing is silently lost: every tick between the honest cursor and the
    # advanced one either has admitted work or lies in the reported unresolved
    # range, which the documented import and --clear-unresolved path resolves.
    with closing(sqlite3.connect(database)) as db:
        worked = {
            datetime.fromisoformat(row[0])
            for row in db.execute("SELECT valid_at FROM notification_work")
        }
    low, high = result.unresolved
    tick = honest
    while tick < cursor(database):
        assert tick in worked or low <= tick < high, tick
        tick += STEP


# The command boundary.


def test_a_forward_jump_between_runs_is_refused_before_anything_changes(
    clocks: Clocks, database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert admit(database, "--since", (T0 - timedelta(hours=2)).isoformat()) == 0
    before = state(database)
    capsys.readouterr()
    clocks.step(DAYS_30)
    assert admit(database) == _time_cli.REFUSED
    error = capsys.readouterr().err
    assert (
        "Time integrity: admit refused" in error and "docs/time-integrity.md" in error
    )
    assert "Nothing was changed" in error
    assert state(database) == before
    clocks.step(-DAYS_30)  # the correction arrives
    assert admit(database) == 0, "no lockout after the clock is right again"
    assert cursor(database) <= T0 + timedelta(hours=1)


def test_the_same_jump_is_accepted_when_the_system_reports_synchronization(
    clocks: Clocks, database: Path
) -> None:
    assert admit(database) == 0
    clocks.step(DAYS_30)
    clocks.sync = SyncEvidence.SYNCHRONIZED
    assert admit(database) == 0
    assert cursor(database) > T0 + timedelta(days=20)


def test_an_operator_may_accept_the_unverifiable_gap_for_one_run(
    clocks: Clocks, database: Path
) -> None:
    assert admit(database) == 0
    clocks.step(timedelta(days=9))
    assert admit(database) == _time_cli.REFUSED
    assert (
        observation_archive_cli.main(
            [
                "--database",
                str(database),
                "--trust-clock",
                "recover-knmi",
                *SELECTION,
                "--admit",
            ]
        )
        == 0
    )


def test_an_implausible_clock_is_refused_even_with_the_override(
    clocks: Clocks, database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clocks.wall = datetime(1970, 1, 1, 0, 1, tzinfo=UTC)
    arguments = ["--trust-clock", "recover-knmi", *SELECTION, "--admit"]
    assert observation_archive_cli.main(["--database", str(database), *arguments]) == 3
    assert "earlier than this software can have existed" in capsys.readouterr().err
    assert not database.exists()


def test_a_backward_correction_protects_recorded_progress(
    clocks: Clocks, database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clocks.run(3600)
    assert admit(database) == 0
    before = state(database)
    clocks.step(-timedelta(hours=1, minutes=30))
    assert admit(database) == _time_cli.REFUSED
    assert "earlier than times already in the archive" in capsys.readouterr().err
    assert state(database) == before
    # Read-only inspection and previews stay available, with a warning.
    assert main(database, "event-status") == 0
    assert main(database, "recover-knmi", *SELECTION) == 0
    warning = capsys.readouterr().err
    assert "anomalous" in warning
    assert state(database) == before


def test_small_corrections_between_runs_are_ordinary(
    clocks: Clocks, database: Path
) -> None:
    clocks.run(600)
    assert admit(database) == 0
    clocks.step(-timedelta(seconds=90))
    assert admit(database) == 0


def test_reception_is_refused_before_connecting_so_nothing_is_acknowledged(
    clocks: Clocks, database: Path, providers: dict[str, Mock]
) -> None:
    clocks.run(3600)
    assert admit(database) == 0
    before = state(database)
    clocks.step(-timedelta(hours=2))
    for command in (
        ["receive-knmi", *SELECTION, "--live"],
        ["collect-knmi", *SELECTION, "--live"],
        ["collect-knmi", *SELECTION, "--live", "--execute"],
    ):
        assert main(database, *command) == _time_cli.REFUSED
    assert providers["mqtt"].call_count == providers["edr"].call_count == 0
    assert state(database) == before


def test_acquisition_is_refused_before_a_group_is_reserved(
    clocks: Clocks, database: Path, providers: dict[str, Mock]
) -> None:
    archive = ObservationArchive(database)
    archive.initialize()
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    archive.record_event(event(TICK), T0, (scope,), EVENTS)
    clocks.run(120)
    clocks.step(-timedelta(hours=3))
    before = state(database)
    for arguments in (
        ["process-knmi", "--execute", "--max-requests", "1"],
        [
            "process-knmi",
            "--execute",
            "--max-requests",
            "1",
            "--expect-group",
            "0" * 16,
        ],
        ["refresh-knmi", *SELECTION, "--execute"],
    ):
        assert main(database, *arguments) == _time_cli.REFUSED
    assert providers["edr"].call_count == 0
    assert state(database) == before


def test_a_system_reporting_no_synchronization_still_receives_and_plans(
    clocks: Clocks,
    database: Path,
    providers: dict[str, Mock],
    capsys: pytest.CaptureFixture[str],
) -> None:
    clocks.sync = SyncEvidence.UNSYNCHRONIZED
    assert admit(database) == 0
    archive = ObservationArchive(database)
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    archive.record_event(event(TICK), T0 - timedelta(minutes=5), (scope,), EVENTS)
    clocks.run(120)
    capsys.readouterr()
    before = state(database)
    assert main(database, "process-knmi", "--execute", "--max-requests", "1") == 3
    assert "acquire refused" in capsys.readouterr().err
    assert providers["edr"].call_count == 0 and state(database) == before
    clocks.sync = SyncEvidence.SYNCHRONIZED  # delayed synchronization arrives
    assert main(database, "process-knmi") == 0


def test_time_status_reports_state_evidence_and_the_matrix_offline(
    clocks: Clocks, database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert admit(database) == 0
    before = database.read_bytes()
    capsys.readouterr()
    clocks.step(DAYS_30)
    assert main(database, "time-status") == 0
    output = capsys.readouterr().out
    assert "Clock  anomalous" in output and "unverified-forward-step" not in output
    assert "Synchronization evidence  unknown" in output
    assert "Scan progress ahead of the clock  no" in output
    assert "acquire" in output and "refused" in output
    assert database.read_bytes() == before


def test_a_wall_clock_step_during_acquisition_starts_nothing_new_and_never_reaches_stored_time(
    clocks: Clocks,
    database: Path,
    providers: dict[str, Mock],
    capsys: pytest.CaptureFixture[str],
) -> None:
    archive = ObservationArchive(database)
    archive.initialize()
    scopes = knmi_refresh.scopes(["A", "B"], ["ta"])
    archive.record_event(event(TICK), T0 - timedelta(minutes=5), scopes, EVENTS)
    clocks.sync = SyncEvidence.SYNCHRONIZED

    def respond(station_id: str, *args: object, **kwargs: object) -> object:
        clocks.step(DAYS_30)  # the jump happens while the request is in flight
        station = knmi_refresh.scopes([station_id], ["ta"])[0].station
        now = time_integrity.now()
        readings = (
            WeatherObservation(station, knmi_refresh.PARAMETERS["ta"], 1.0, TICK, now),
        )
        return knmi_edr.StationObservations(
            station, None, now, readings, (), 1, (TICK,)
        )

    providers["edr"].side_effect = respond
    assert main(database, "process-knmi", "--execute", "--max-requests", "2") == 0
    output = capsys.readouterr().out
    assert "Provider requests 1" in output
    assert "the clock stopped being trustworthy" in output
    assert providers["edr"].call_count == 1
    (row,) = [
        observation
        for station in ("A", "B")
        for observation in archive.query_observations(
            knmi_refresh.scopes([station], ["ta"])[0].station, history=True
        )
    ]
    assert row.first_available_at is not None
    assert row.first_available_at < T0 + timedelta(hours=1)
    assert row.first_retrieved_at is not None
    assert row.first_retrieved_at < T0 + timedelta(hours=1)
    pending = archive.pending_work(10)
    assert [(item.station_id, item.state) for item in pending] != []


@pytest.mark.parametrize("retention_permitted", [False, True])
def test_retention_waits_for_a_trusted_clock(
    database: Path, retention_permitted: bool
) -> None:
    archive = ObservationArchive(database)
    archive.initialize()
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    old = TICK - timedelta(days=12)
    archive.record_event(event(old), old + timedelta(minutes=5), (scope,), EVENTS)
    at = old + timedelta(minutes=10)
    claimed = archive.claim_work(at, EVENTS, knmi_refresh.POLICY, oldest=False).claim
    assert claimed is not None
    station = scope.station
    readings = (
        WeatherObservation(station, knmi_refresh.PARAMETERS["ta"], 1.0, old, at),
    )
    acquisition = TickAcquisition(
        station,
        knmi_edr.COLLECTION,
        knmi_edr.DATASET_VERSION,
        at,
        readings,
        frozenset({old}),
    )
    verdict = assess(claimed.group, knmi_refresh.variables(("ta",)), acquisition)
    assert (
        archive.finish_work(claimed, at, EVENTS, acquisition, verdict).result
        == "stored"
    )
    cycle = run_cycle(
        archive,
        EVENTS,
        knmi_refresh.POLICY,
        knmi_refresh.variables,
        lambda claim: pytest.fail("nothing is eligible"),
        clock=lambda: TICK,
        sleep=lambda seconds: None,
        budget=1,
        may_prune=lambda: retention_permitted,
    )
    events = archive.collection_summary(SOURCE, TICK, EVENTS).events
    assert (cycle.pruned > 0, events) == (
        (True, 0) if retention_permitted else (False, 1)
    )


def test_credential_rejection_takes_precedence_over_the_clock_gate(
    clocks: Clocks,
    database: Path,
    providers: dict[str, Mock],
    capsys: pytest.CaptureFixture[str],
) -> None:
    clocks.wall = datetime(1970, 1, 1, tzinfo=UTC)
    key = "dummy-edr-key-for-time-tests"
    assert main(database, "recover-knmi", "--station", key, "--parameters", "ta") == 2
    assert key not in capsys.readouterr().err
    assert not database.exists()


def test_unsupported_budgets_fail_before_the_clock_is_assessed(
    clocks: Clocks, database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clocks.wall = datetime(1970, 1, 1, tzinfo=UTC)
    with pytest.raises(SystemExit) as stop:
        main(database, "collect-knmi", *SELECTION, "--max-messages", "101")
    assert stop.value.code == 2
    assert not database.exists()


def test_every_command_names_the_operations_it_needs() -> None:
    import argparse

    def args(command: str, **options: object) -> argparse.Namespace:
        return argparse.Namespace(command=command, **options)

    expectations = [
        (args("stats"), (Operation.READ,)),
        (args("event-status"), (Operation.READ,)),
        (args("receive-knmi", live=False), (Operation.PREVIEW,)),
        (args("receive-knmi", live=True), (Operation.RECEIVE,)),
        (args("recover-knmi", admit=False), (Operation.PREVIEW,)),
        (args("recover-knmi", admit=True), (Operation.ADMIT,)),
        (args("process-knmi", execute=False), (Operation.PREVIEW,)),
        (args("process-knmi", execute=True), (Operation.ACQUIRE,)),
        (args("collect-knmi", live=False, execute=False), (Operation.PREVIEW,)),
        (
            args("collect-knmi", live=True, execute=False),
            (Operation.RECEIVE, Operation.ADMIT),
        ),
        (
            args("collect-knmi", live=True, execute=True),
            (Operation.RECEIVE, Operation.ADMIT, Operation.ACQUIRE),
        ),
        (
            args("collect-knmi", live=False, execute=True),
            (Operation.ADMIT, Operation.ACQUIRE),
        ),
        (args("refresh-knmi", execute=True), (Operation.ACQUIRE,)),
        (args("refresh-status"), (Operation.READ,)),
        (args("import-knmi", execute=False), (Operation.PREVIEW,)),
        (args("import-wow", execute=True), (Operation.ACQUIRE,)),
        (args("ingest-knmi"), (Operation.ACQUIRE,)),
        (args("ingest-wow"), (Operation.ACQUIRE,)),
    ]
    for namespace, needed in expectations:
        assert _time_cli.operations(namespace) == needed, namespace.command


# Evidence read from the archive.


def test_evidence_is_empty_for_a_missing_or_unreadable_archive(tmp_path: Path) -> None:
    missing = ObservationArchive(tmp_path / "absent.sqlite3")
    assert missing.time_evidence(T0, STEP) == time_integrity.Evidence()
    damaged = tmp_path / "damaged.sqlite3"
    damaged.write_bytes(b"not a database" * 100)
    assert (
        ObservationArchive(damaged).time_evidence(T0, STEP) == time_integrity.Evidence()
    )
    assert not (tmp_path / "absent.sqlite3").exists()


def test_the_high_water_mark_reads_what_happened_and_ignores_deadlines(
    database: Path,
) -> None:
    archive = ObservationArchive(database)
    archive.initialize()
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    archive.record_event(event(TICK), T0, (scope,), EVENTS)
    # Holds, leases and due times are deadlines in the future by design.
    archive.record_connection_failure(
        SOURCE, T0, "transient", timedelta(days=60), failures=1
    )
    claimed = archive.claim_work(
        T0 + timedelta(minutes=2), EVENTS, knmi_refresh.POLICY, oldest=False
    )
    assert claimed.claim is not None
    before = database.read_bytes()
    evidence = archive.time_evidence(T0 + timedelta(minutes=2), STEP)
    assert evidence.high_water is not None
    assert T0 <= evidence.high_water <= T0 + timedelta(minutes=2)
    assert evidence.provider_time == TICK
    assert not evidence.future_progress
    assert database.read_bytes() == before, "reading evidence must not write"


def test_scan_progress_ahead_of_the_clock_is_detected_in_an_existing_archive(
    database: Path,
) -> None:
    archive = ObservationArchive(database)
    archive.initialize()
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    archive.plan_recovery(
        [scope],
        T0 + DAYS_30,
        RECOVERY,
        EVENTS,
        since=T0 + DAYS_30 - timedelta(days=1),
        admit=True,
    )
    assert archive.time_evidence(T0 + DAYS_30, STEP).future_progress is False
    ahead = archive.time_evidence(T0 + timedelta(hours=1), STEP)
    assert ahead.future_progress and ahead.high_water is not None
    assert ahead.high_water > T0 + timedelta(days=29)


def test_the_remediation_path_keeps_every_recovery_obligation(
    clocks: Clocks, database: Path
) -> None:
    """Pending work and cursors survive a refused run, and recovery needs no repair."""
    assert admit(database, "--since", (T0 - timedelta(hours=3)).isoformat()) == 0
    archive = ObservationArchive(database)
    pending = archive.pending_work(1000)
    assert pending
    snapshot = state(database)
    clocks.step(DAYS_30)
    for arguments in (
        ["recover-knmi", *SELECTION, "--admit", "--clear-unresolved"],
        ["recover-knmi", *SELECTION, "--admit", "--sweep-hours", "24"],
    ):
        assert main(database, *arguments) == _time_cli.REFUSED
    assert state(database) == snapshot
    clocks.step(-DAYS_30)
    assert admit(database) == 0
    assert {(item.id, item.valid_at) for item in archive.pending_work(1000)} >= {
        (item.id, item.valid_at) for item in pending
    }


def test_a_clock_change_during_planning_cannot_reach_the_stored_scan_time(
    clocks: Clocks, database: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = ObservationArchive.plan_recovery

    def stepping_plan(
        self: ObservationArchive, *args: object, **kwargs: object
    ) -> object:
        clocks.step(DAYS_30)
        return original(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(ObservationArchive, "plan_recovery", stepping_plan)
    assert admit(database) == 0
    with closing(sqlite3.connect(database)) as db:
        (scanned,) = db.execute("SELECT scanned_at FROM recovery_scopes").fetchone()
    assert datetime.fromisoformat(scanned) < T0 + timedelta(hours=1)
    assert cursor(database) <= T0 + timedelta(hours=1)


def test_planners_with_different_clocks_cannot_both_move_the_cursor(
    clocks: Clocks, database: Path
) -> None:
    assert admit(database, "--since", (T0 - timedelta(hours=1)).isoformat()) == 0
    honest = cursor(database)
    clocks.step(DAYS_30)  # a second process whose clock ran ahead
    assert admit(database) == _time_cli.REFUSED
    assert cursor(database) == honest
    clocks.step(-DAYS_30)
    clocks.run(600)
    assert admit(database) == 0
    assert cursor(database) >= honest


def test_a_provider_hold_survives_a_clock_jump_and_a_confirmation(
    clocks: Clocks, database: Path, providers: dict[str, Mock]
) -> None:
    archive = ObservationArchive(database)
    archive.initialize()
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    archive.record_event(event(TICK), T0 - timedelta(minutes=5), (scope,), EVENTS)
    claimed = archive.claim_work(T0, EVENTS, knmi_refresh.POLICY, oldest=False).claim
    assert claimed is not None
    archive.fail_work(
        claimed,
        T0,
        EVENTS,
        knmi_refresh.POLICY,
        AcquisitionFailure(
            "rate-limited", source_wide=True, retry_after=timedelta(hours=1)
        ),
    )
    held = state(database)
    clocks.step(timedelta(days=9))  # the hold would expire if this clock were believed
    fingerprint = next(
        group.fingerprint
        for group in __import__(
            "habiwise.event_collection", fromlist=["x"]
        ).plan_groups(archive.pending_work(10), clocks.wall, EVENTS)
    )
    for extra in ([], ["--expect-group", fingerprint]):
        assert (
            main(database, "process-knmi", "--execute", "--max-requests", "1", *extra)
            == 3
        )
    assert providers["edr"].call_count == 0 and state(database) == held


# The unrelated-test fixture replaces the guard factory, so these tests restore
# the production factory to prove it never writes or creates an archive file.
@pytest.fixture
def production_guard() -> None:
    _time_cli.use_guard_factory(_time_cli.default_guard)


def _files(directory: Path) -> list[tuple[str, str]]:
    return sorted(
        (path.name, hashlib.sha256(path.read_bytes()).hexdigest())
        for path in directory.iterdir()
    )


@pytest.mark.parametrize(
    "command",
    [
        ["time-status"],
        ["recover-knmi", *SELECTION],
        ["collect-knmi", *SELECTION],
        ["process-knmi"],
    ],
)
def test_the_production_guard_creates_no_archive_for_reads_and_previews(
    tmp_path: Path, production_guard: None, command: list[str]
) -> None:
    database = tmp_path / "absent.sqlite3"

    assert observation_archive_cli.main(["--database", str(database), *command]) == 0
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "command",
    [
        ["time-status"],
        ["recover-knmi", *SELECTION],
        ["collect-knmi", *SELECTION],
        ["process-knmi"],
        ["event-status"],
    ],
)
def test_the_production_guard_leaves_a_valid_archive_byte_identical(
    tmp_path: Path, production_guard: None, command: list[str]
) -> None:
    database = tmp_path / "archive.sqlite3"
    ObservationArchive(database).initialize()
    before = _files(tmp_path)

    assert observation_archive_cli.main(["--database", str(database), *command]) == 0
    assert _files(tmp_path) == before


def test_the_production_guard_rejects_an_incompatible_archive_unchanged(
    tmp_path: Path, production_guard: None
) -> None:
    database = tmp_path / "newer.sqlite3"
    with closing(sqlite3.connect(database)) as db:
        db.execute("CREATE TABLE other (value)")
        db.execute("PRAGMA user_version = 7")
        db.commit()
    before = _files(tmp_path)

    status = observation_archive_cli.main(["--database", str(database), "process-knmi"])

    assert status == 1
    assert _files(tmp_path) == before
