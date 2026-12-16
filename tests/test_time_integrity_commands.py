"""Clock trust at the command boundary: statuses, messages, mid-run anomalies and recovery."""

import hashlib
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
from _time_support import (
    EVENTS,
    SELECTION,
    T0,
    TICK,
    Clocks,
    cursor,
    event,
    execute,
    snapshot,
)

from habiwise import (
    _time_cli,
    knmi_edr,
    knmi_notifications,
    knmi_refresh,
    observation_archive_cli,
    time_integrity,
)
from habiwise.observation_archive import ObservationArchive
from habiwise.provider_refresh import AcquisitionFailure
from habiwise.time_integrity import KernelClock, Operation, SyncEvidence
from habiwise.weather_observations import WeatherObservation

SYNC = SyncEvidence.SYNCHRONIZED
UNSYNC = SyncEvidence.UNSYNCHRONIZED
DAYS_30 = timedelta(days=30)
REFUSED = 3  # the established exit status for a clock refusal


def stamp(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


@pytest.fixture
def clocks(monkeypatch: pytest.MonkeyPatch) -> Clocks:
    """Each command reads these clocks, as a new process would."""
    fake = Clocks()
    fake.install()
    monkeypatch.setattr("time.sleep", fake.run)  # waits advance both clocks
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


def main(database: Path, *arguments: str, trust: bool = False) -> int:
    prefix = ["--database", str(database)] + (["--trust-clock"] if trust else [])
    return observation_archive_cli.main([*prefix, *arguments])


def admit(database: Path, *extra: str, trust: bool = False) -> int:
    return main(database, "recover-knmi", *SELECTION, "--admit", *extra, trust=trust)


def seeded(database: Path, minutes_ago: int = 5) -> ObservationArchive:
    archive = ObservationArchive(database)
    archive.initialize()
    scopes = knmi_refresh.scopes(["A", "B"], ["ta"])
    archive.record_event(
        event(TICK), T0 - timedelta(minutes=minutes_ago), scopes, EVENTS
    )
    return archive


# --- Startup: the fail-closed table ---------------------------------------------------------


def test_without_evidence_durable_commands_are_refused_before_anything_changes(
    clocks: Clocks, database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    archive = seeded(database)
    before = snapshot(database)
    capsys.readouterr()
    assert admit(database) == REFUSED
    error = capsys.readouterr().err
    assert "admit refused" in error and "no current synchronization evidence" in error
    assert "Nothing was changed" in error and "docs/time-integrity.md" in error
    assert snapshot(database) == before
    assert archive.pending_work(10)


def test_a_fresh_archive_is_refused_on_a_clock_far_ahead_without_evidence(
    clocks: Clocks, database: Path
) -> None:
    clocks.step(DAYS_30)
    assert main(database, "init") == 0  # creating the file is not a time decision
    assert admit(database) == REFUSED
    clocks.sync = SYNC
    assert admit(database) == 0


@pytest.mark.parametrize("days", [1, 6, 7, 8, 30])
def test_a_forward_jump_over_history_is_accepted_only_with_positive_evidence(
    clocks: Clocks, database: Path, days: int
) -> None:
    clocks.sync = SYNC
    assert admit(database) == 0
    clocks.sync = SyncEvidence.UNKNOWN
    clocks.step(timedelta(days=days))
    assert admit(database) == REFUSED
    clocks.sync = SYNC  # the correct clock after an extended offline period
    assert admit(database) == 0


def test_an_explicitly_unsynchronized_system_is_refused_and_attestation_does_not_help(
    clocks: Clocks, database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clocks.sync = UNSYNC
    assert admit(database) == REFUSED
    assert admit(database, trust=True) == REFUSED
    assert "unsynchronized" in capsys.readouterr().err
    assert not database.exists()


def test_operator_attestation_permits_admission_for_one_run_only(
    clocks: Clocks, database: Path
) -> None:
    clocks.step(DAYS_30)
    assert admit(database) == REFUSED
    assert admit(database, trust=True) == 0
    assert admit(database) == REFUSED, "attestation is never persisted"


@pytest.mark.parametrize("implausible", [True, False])
def test_attestation_cannot_override_an_anomaly(
    clocks: Clocks,
    database: Path,
    capsys: pytest.CaptureFixture[str],
    implausible: bool,
) -> None:
    clocks.sync = SYNC
    assert admit(database) == 0
    before = snapshot(database)
    if implausible:
        clocks.wall = datetime(1970, 1, 1, 0, 1, tzinfo=UTC)
    else:
        clocks.step(-timedelta(hours=3))  # behind what the archive recorded
    assert admit(database, trust=True) == REFUSED
    assert "anomalous" in capsys.readouterr().err
    assert snapshot(database) == before


def test_attestation_cannot_override_provider_data_ahead_of_the_clock(
    clocks: Clocks, database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    archive = ObservationArchive(database)
    archive.initialize()
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    archive.record_event(event(T0 + timedelta(days=2)), T0, (scope,), EVENTS)
    assert admit(database, trust=True) == REFUSED
    assert "published" in capsys.readouterr().err


def test_a_synchronized_clock_cannot_outvote_history_stamped_ahead(
    clocks: Clocks, database: Path
) -> None:
    clocks.sync = SYNC
    assert admit(database) == 0
    execute(
        database,
        "UPDATE recovery_scopes SET scanned_at = ?",
        stamp(T0 + timedelta(days=9)),
    )
    assert admit(database) == REFUSED
    assert main(database, "event-status") == 0  # inspection stays available


def test_small_corrections_between_runs_are_ordinary(
    clocks: Clocks, database: Path
) -> None:
    clocks.sync = SYNC
    clocks.run(600)
    assert admit(database) == 0
    clocks.step(-timedelta(seconds=90))
    assert admit(database) == 0


def test_reads_and_previews_stay_available_and_warn_when_the_clock_is_unproven(
    clocks: Clocks, database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    seeded(database)
    before = snapshot(database)
    capsys.readouterr()
    for command in (
        ["event-status"],
        ["stats"],
        ["recover-knmi", *SELECTION],
        ["process-knmi"],
        ["collect-knmi", *SELECTION],
    ):
        assert main(database, *command) == 0, command
    output = capsys.readouterr().out
    assert output.count("Caution: the clock is unverified") >= 3
    assert "may be wrong; nothing was reserved or consumed" in output
    assert snapshot(database) == before


def test_reception_is_refused_before_connecting_so_nothing_is_acknowledged(
    clocks: Clocks, database: Path, providers: dict[str, Mock]
) -> None:
    seeded(database)
    before = snapshot(database)
    for command in (
        ["receive-knmi", *SELECTION, "--live"],
        ["collect-knmi", *SELECTION, "--live"],
        ["collect-knmi", *SELECTION, "--live", "--execute"],
    ):
        assert main(database, *command) == REFUSED, command
    assert providers["mqtt"].call_count == providers["edr"].call_count == 0
    assert snapshot(database) == before


def test_acquisition_is_refused_before_a_group_is_reserved(
    clocks: Clocks, database: Path, providers: dict[str, Mock]
) -> None:
    seeded(database)
    before = snapshot(database)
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
        assert main(database, *arguments) == REFUSED, arguments
    assert providers["edr"].call_count == 0
    assert snapshot(database) == before


def test_time_status_reports_evidence_matrix_and_held_scopes_offline(
    clocks: Clocks, database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clocks.sync = SYNC
    assert admit(database, "--since", stamp(T0 - timedelta(hours=2))) == 0
    execute(
        database,
        "UPDATE recovery_scopes SET scan_cursor = ?",
        stamp(T0 + timedelta(days=9)),
    )
    before = database.read_bytes()
    capsys.readouterr()
    assert main(database, "time-status") == 0
    output = capsys.readouterr().out
    assert "Clock  trusted (a recovery scope holds scan progress" in output
    assert "Synchronization evidence  synchronized" in output
    assert "Latest recorded time comes from  recovery_scopes.scanned_at" in output
    assert "Held  A" in output and "Recovery admission for them is held" in output
    assert "prune" in output and "attested" in output
    assert database.read_bytes() == before


# --- Exit statuses and in-run anomalies ----------------------------------------------------


def edr_response(station_id: str) -> knmi_edr.StationObservations:
    station = knmi_refresh.scopes([station_id], ["ta"])[0].station
    now = time_integrity.now()
    readings = (
        WeatherObservation(station, knmi_refresh.PARAMETERS["ta"], 1.0, TICK, now),
    )
    return knmi_edr.StationObservations(station, None, now, readings, (), 1, (TICK,))


def test_a_clock_stepped_during_acquisition_stops_with_status_three_and_stores_nothing_stepped(
    clocks: Clocks,
    database: Path,
    providers: dict[str, Mock],
    capsys: pytest.CaptureFixture[str],
) -> None:
    archive = seeded(database)
    clocks.sync = SYNC

    def respond(station_id: str, *args: object, **kwargs: object) -> object:
        clocks.step(DAYS_30)  # the jump happens while the request is in flight
        return edr_response(station_id)

    providers["edr"].side_effect = respond
    capsys.readouterr()
    status = main(database, "process-knmi", "--execute", "--max-requests", "2")
    captured = capsys.readouterr()
    assert status == REFUSED
    assert providers["edr"].call_count == 1, "nothing new was started after the step"
    assert "Provider requests 1" in captured.out
    assert "Unrecorded responses 1" in captured.out
    assert "the clock stopped being trustworthy" in captured.out
    assert "Nothing was changed" not in captured.err + captured.out
    assert archive.pending_work(10), "the work stays pending for a fresh invocation"
    with closing(sqlite3.connect(database)) as db:
        stored = db.execute("SELECT COUNT(*) FROM observation_retrievals").fetchone()[0]
        (attempted,) = db.execute(
            "SELECT MAX(attempted_at) FROM refresh_sources"
        ).fetchone()
    assert stored == 0, "no availability stamp was fabricated for the unstored response"
    assert datetime.fromisoformat(attempted) < T0 + timedelta(hours=1)


def test_a_step_during_the_spacing_wait_stops_before_the_second_request(
    clocks: Clocks,
    database: Path,
    providers: dict[str, Mock],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seeded(database)
    clocks.sync = SYNC

    def respond(station_id: str, *args: object, **kwargs: object) -> object:
        return edr_response(station_id)

    def jump(seconds: float) -> None:
        clocks.run(seconds)
        if providers["edr"].call_count:  # the wait between two requests
            clocks.step(DAYS_30)

    providers["edr"].side_effect = respond
    monkeypatch.setattr("time.sleep", jump)
    capsys.readouterr()
    status = main(database, "process-knmi", "--execute", "--max-requests", "2")
    output = capsys.readouterr()
    assert providers["edr"].call_count == 1
    assert status == REFUSED
    assert "Provider requests 1" in output.out
    assert "the clock stopped being trustworthy" in output.out
    with closing(sqlite3.connect(database)) as db:
        (stored,) = db.execute("SELECT COUNT(*) FROM observation_retrievals").fetchone()
    assert stored == 1, "the response received before the step was stored"


def test_a_step_cannot_make_collection_reconnect_or_acknowledge(
    clocks: Clocks,
    database: Path,
    providers: dict[str, Mock],
    capsys: pytest.CaptureFixture[str],
) -> None:
    ObservationArchive(database).initialize()
    clocks.sync = SYNC
    calls = 0

    def connect(*args: object, **kwargs: object) -> None:
        nonlocal calls
        calls += 1
        clocks.step(DAYS_30)
        raise knmi_notifications.NotificationError("transient", "connection lost")

    providers["mqtt"].side_effect = connect
    status = main(
        database, "collect-knmi", *SELECTION, "--live", "--max-connections", "3"
    )
    assert status == REFUSED
    assert calls == 1, "no reconnect was started after the step"
    assert "Nothing was changed" not in capsys.readouterr().err


def test_a_held_scope_makes_an_admission_run_exit_nonzero_and_changes_nothing(
    clocks: Clocks, database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clocks.sync = SYNC
    assert admit(database) == 0
    execute(
        database,
        "UPDATE recovery_scopes SET scan_cursor = ?",
        stamp(T0 + timedelta(days=9)),
    )
    before = snapshot(database)
    capsys.readouterr()
    assert admit(database) == REFUSED
    captured = capsys.readouterr()
    assert "HELD" in captured.out and "does not change that" in captured.out
    assert "--repair-future-cursor" in captured.out
    assert snapshot(database) == before
    assert main(database, "recover-knmi", *SELECTION) == 0, (
        "the preview stays available"
    )
    assert snapshot(database) == before


def test_repairing_a_future_cursor_needs_admit_and_evidence_and_keeps_observations(
    clocks: Clocks, database: Path
) -> None:
    clocks.sync = SYNC
    assert main(database, "recover-knmi", *SELECTION, "--repair-future-cursor") == 2
    both = ["--admit", "--repair-future-cursor", "--clear-unresolved"]
    assert main(database, "recover-knmi", *SELECTION, *both) == 2
    assert admit(database, "--since", stamp(T0 - timedelta(hours=2))) == 0
    ahead = T0 + timedelta(days=9)
    execute(database, "UPDATE recovery_scopes SET scan_cursor = ?", stamp(ahead))
    clocks.sync = SyncEvidence.UNKNOWN
    assert admit(database, "--repair-future-cursor", trust=True) == REFUSED
    assert cursor(database) == ahead
    clocks.sync = SYNC
    before = snapshot(database)
    assert admit(database, "--repair-future-cursor") == 0
    after = snapshot(database)
    assert cursor(database) < ahead
    for table in ("observations", "observation_retrievals", "notification_events"):
        assert after[table] == before[table]


def test_a_clock_change_during_planning_cannot_reach_the_stored_scan_time(
    clocks: Clocks, database: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clocks.sync = SYNC
    original = ObservationArchive.plan_recovery

    def stepping_plan(
        self: ObservationArchive, *args: object, **kwargs: object
    ) -> object:
        clocks.step(DAYS_30)
        return original(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(ObservationArchive, "plan_recovery", stepping_plan)
    assert admit(database) == REFUSED, "the step is detected at the durable boundary"
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT scanned_at FROM recovery_scopes").fetchall() == []


def test_a_provider_hold_survives_a_clock_jump_and_a_confirmation(
    clocks: Clocks, database: Path, providers: dict[str, Mock]
) -> None:
    archive = seeded(database)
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
    held = snapshot(database)
    clocks.step(timedelta(days=9))  # the hold would expire if this clock were believed
    for extra in ([], ["--expect-group", "0" * 16]):
        status = main(
            database, "process-knmi", "--execute", "--max-requests", "1", *extra
        )
        assert status == REFUSED
    assert providers["edr"].call_count == 0 and snapshot(database) == held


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
    clocks: Clocks, database: Path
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

    def recover(admit: bool, repair: bool) -> argparse.Namespace:
        return args("recover-knmi", admit=admit, repair_future_cursor=repair)

    expectations = [
        (args("stats"), (Operation.READ,)),
        (args("event-status"), (Operation.READ,)),
        (args("time-status"), (Operation.READ,)),
        (args("receive-knmi", live=False), (Operation.PREVIEW,)),
        (args("receive-knmi", live=True), (Operation.RECEIVE,)),
        (recover(False, False), (Operation.PREVIEW,)),
        (recover(True, False), (Operation.ADMIT,)),
        (recover(True, True), (Operation.REPAIR,)),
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


# --- The production guard factory ------------------------------------------------------------


@pytest.fixture
def production_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real factory and the real probe, with only the kernel read replaced."""
    _time_cli.use_guard_factory(_time_cli.default_guard)
    monkeypatch.setattr(time_integrity, "_read_kernel_clock", lambda: None)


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


def test_the_production_factory_refuses_durable_work_when_the_platform_gives_no_evidence(
    tmp_path: Path, production_guard: None, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "archive.sqlite3"
    ObservationArchive(database).initialize()
    before = _files(tmp_path)
    status = observation_archive_cli.main(
        ["--database", str(database), "recover-knmi", *SELECTION, "--admit"]
    )
    assert status == REFUSED
    assert "no current synchronization evidence" in capsys.readouterr().err
    assert _files(tmp_path) == before


def test_the_production_factory_follows_the_kernel_clock_state(
    tmp_path: Path, production_guard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "archive.sqlite3"
    monkeypatch.setattr(
        time_integrity, "_read_kernel_clock", lambda: KernelClock(0, 0, 500)
    )
    admitted = ["--database", str(database), "recover-knmi", *SELECTION, "--admit"]
    assert observation_archive_cli.main(admitted) == 0
    monkeypatch.setattr(
        time_integrity, "_read_kernel_clock", lambda: KernelClock(5, 0x40, 500)
    )
    assert observation_archive_cli.main(admitted) == REFUSED


def test_a_second_process_changing_the_archive_after_startup_is_seen(
    clocks: Clocks, database: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The archive changes after this invocation started and before its write."""
    clocks.sync = SYNC
    assert admit(database) == 0
    poison = (
        "import sqlite3,sys;db=sqlite3.connect(sys.argv[1]);"
        'db.execute("UPDATE recovery_scopes SET scanned_at=?",(sys.argv[2],));'
        "db.commit()"
    )
    original = ObservationArchive.plan_recovery
    launched: list[bool] = []

    def poisoned_then_planned(
        self: ObservationArchive, *args: object, **kwargs: object
    ) -> object:
        if not launched:  # the guard exists and startup evidence was already read
            launched.append(True)
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-c",
                    poison,
                    str(database),
                    stamp(T0 + DAYS_30),
                ],
                check=True,
            )
        return original(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(ObservationArchive, "plan_recovery", poisoned_then_planned)
    clocks.run(600)
    before_poison = snapshot(database)
    assert admit(database) == REFUSED
    assert launched
    after = snapshot(database)
    assert (
        after["recovery_scopes"] != before_poison["recovery_scopes"]
    )  # only the poison
    assert [
        row
        for table, rows in after.items()
        if table != "recovery_scopes"
        for row in rows
    ] == [
        row
        for table, rows in before_poison.items()
        if table != "recovery_scopes"
        for row in rows
    ]


def test_planners_with_different_clocks_cannot_both_move_the_cursor(
    clocks: Clocks, database: Path
) -> None:
    clocks.sync = SYNC
    assert admit(database, "--since", stamp(T0 - timedelta(hours=1))) == 0
    honest = cursor(database)
    clocks.step(DAYS_30)  # a second process whose clock ran ahead, unproven
    clocks.sync = SyncEvidence.UNKNOWN
    assert admit(database) == REFUSED
    assert cursor(database) == honest
    clocks.step(-DAYS_30)
    clocks.sync = SYNC
    clocks.run(600)
    assert admit(database) == 0
    assert cursor(database) >= honest


def test_the_remediation_path_keeps_every_recovery_obligation(
    clocks: Clocks, database: Path
) -> None:
    """Refused runs keep pending work and cursors, and recovery needs no repair."""
    clocks.sync = SYNC
    assert admit(database, "--since", stamp(T0 - timedelta(hours=3))) == 0
    archive = ObservationArchive(database)
    pending = archive.pending_work(1000)
    assert pending
    before = snapshot(database)
    clocks.step(DAYS_30)
    clocks.sync = SyncEvidence.UNKNOWN
    for arguments in (
        ["recover-knmi", *SELECTION, "--admit", "--clear-unresolved"],
        ["recover-knmi", *SELECTION, "--admit", "--sweep-hours", "24"],
    ):
        assert main(database, *arguments) == REFUSED
    assert snapshot(database) == before
    clocks.step(-DAYS_30)
    clocks.sync = SYNC
    assert admit(database) == 0
    assert {(item.id, item.valid_at) for item in archive.pending_work(1000)} >= {
        (item.id, item.valid_at) for item in pending
    }


def test_a_backward_correction_protects_recorded_progress(
    clocks: Clocks, database: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clocks.sync = SYNC
    clocks.run(3600)
    assert admit(database) == 0
    before = snapshot(database)
    clocks.step(-timedelta(hours=1, minutes=30))  # synchronized, yet behind history
    capsys.readouterr()
    assert admit(database) == REFUSED
    assert "earlier than times already in the archive" in capsys.readouterr().err
    assert snapshot(database) == before
    # Read-only inspection and previews stay available, with a warning.
    assert main(database, "event-status") == 0
    assert main(database, "recover-knmi", *SELECTION) == 0
    assert "anomalous" in capsys.readouterr().err
    assert snapshot(database) == before


@pytest.mark.parametrize("command", ["refresh", "import"])
def test_a_step_inside_the_first_fetch_of_a_loop_stores_nothing_and_exits_three(
    clocks: Clocks,
    database: Path,
    providers: dict[str, Mock],
    monkeypatch: pytest.MonkeyPatch,
    command: str,
) -> None:
    clocks.sync = SYNC
    assert main(database, "init") == 0

    fetched: list[str] = []

    def respond(station_id: str, *args: object, **kwargs: object) -> object:
        fetched.append(station_id)
        clocks.step(DAYS_30)  # the jump happens inside the request
        return edr_response(station_id)

    if command == "refresh":
        monkeypatch.setattr(knmi_edr, "fetch_observations", respond)
        arguments = ["refresh-knmi", *SELECTION, "--execute"]
    else:
        monkeypatch.setattr(knmi_edr, "fetch_history", respond)
        start = TICK - timedelta(hours=2)
        arguments = [
            "import-knmi",
            *SELECTION,
            *("--start", stamp(start), "--end", stamp(start + timedelta(hours=1))),
            "--execute",
        ]
    before = snapshot(database)
    assert main(database, *arguments) == REFUSED
    after = snapshot(database)
    for table in ("observations", "observation_retrievals", "stations"):
        assert after[table] == before[table], table
    assert fetched == ["A"], "exactly one request was made before the step"
    changed = {table for table in after if after[table] != before[table]}
    assert "refresh_sources" in changed, "the attempt stays recorded"
