"""Bounded collection sessions: reconnect supervision, acquisition budgets and the CLI."""

import random
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from habiwise import knmi_edr, knmi_notifications, knmi_refresh, observation_archive_cli
from habiwise.collection_session import (
    Emit,
    Reception,
    SessionBudget,
    SessionBudgetError,
    acquire_within_budget,
    receive_with_reconnect,
)
from habiwise.event_collection import (
    Claim,
    ClaimResult,
    CycleResult,
    ProviderEvent,
    TickAcquisition,
)
from habiwise.knmi_notifications import (
    NotificationError,
    ReceiptError,
    SessionLimits,
    TransientError,
)
from habiwise.observation_archive import ObservationArchive
from habiwise.recovery import LOCAL, PERMANENT, TRANSIENT, ReconnectPolicy
from habiwise.weather_observations import StationIdentity

RECONNECT = knmi_refresh.RECONNECT_POLICY
EVENTS = knmi_refresh.EVENT_POLICY
GATE = knmi_refresh.POLICY
SOURCE = knmi_notifications.SOURCE
NOW = datetime(2026, 12, 15, 15, 3, 40, tzinfo=UTC)
TICK = datetime(2026, 12, 15, 14, 50, tzinfo=UTC)


class Script:
    """A scripted sequence of connection attempts and a fake monotonic clock."""

    def __init__(self, *steps: object) -> None:
        self.steps = list(steps)
        self.limits: list[SessionLimits] = []
        self.sleeps: list[float] = []
        self.failures: list[tuple[str, int]] = []
        self.records: list[dict[str, object]] = []
        self.clock = 0.0

    def monotonic(self) -> float:
        return self.clock

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.clock += seconds

    def attempt(self, limits: SessionLimits, emit: Emit) -> None:
        self.limits.append(limits)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        assert callable(step)
        step(emit)

    def run(
        self, budget: SessionBudget, policy: ReconnectPolicy = RECONNECT, seed: int = 7
    ) -> Reception:
        return receive_with_reconnect(
            self.attempt,
            budget,
            policy,
            record_failure=lambda kind, count: self.failures.append((kind, count)),
            emit=self.records.append,
            rng=random.Random(seed),
            sleep=self.sleep,
            monotonic=self.monotonic,
        )


def connected(present: bool = False, deliveries: int = 0, end: str = "timed_out"):  # type: ignore[no-untyped-def]
    def step(emit: Emit) -> None:
        emit({"status": "connected", "session_present": present})
        for _ in range(deliveries):
            emit({"status": "new", "qos": 1})
        emit({"status": end, "received": deliveries})

    return step


def lost_after_connect(present: bool = True, deliveries: int = 0):  # type: ignore[no-untyped-def]
    def step(emit: Emit) -> None:
        emit({"status": "connected", "session_present": present})
        for _ in range(deliveries):
            emit({"status": "new", "qos": 1})
        raise TransientError("KNMI MQTT transport ended during receiving.")

    return step


def test_clean_session_makes_one_connection_and_never_waits() -> None:
    script = Script(connected(end="timed_out"))
    result = script.run(SessionBudget(seconds=60))
    assert (result.attempts, result.stop, script.sleeps) == (1, "timed_out", [])
    assert script.limits == [SessionLimits(60, 100)]


def test_transient_failures_back_off_exponentially_within_jitter_and_the_maximum() -> (
    None
):
    policy = ReconnectPolicy(
        timedelta(seconds=5),
        timedelta(seconds=60),
        0.2,
        8,
        timedelta(hours=1),
        timedelta(minutes=5),
    )
    script = Script(*[TransientError("down")] * 6, connected())
    result = script.run(SessionBudget(seconds=3600, connections=8), policy)
    assert result.stop == "timed_out" and result.attempts == 7
    bases = [5, 10, 20, 40, 60, 60]
    assert len(script.sleeps) == 6
    for delay, base in zip(script.sleeps, bases, strict=True):
        assert base * 0.8 <= delay <= min(60, base * 1.2)
    assert script.failures == [(TRANSIENT, count) for count in range(1, 7)]


def test_jitter_is_deterministic_for_a_seeded_generator() -> None:
    def delays(seed: int) -> list[float]:
        script = Script(TransientError("a"), TransientError("b"), connected())
        script.run(SessionBudget(seconds=600), seed=seed)
        return script.sleeps

    assert delays(3) == delays(3) and delays(3) != delays(4)


def test_attempts_are_exhausted_without_a_final_wait() -> None:
    script = Script(*[TransientError("down")] * 3)
    result = script.run(SessionBudget(seconds=600, connections=3))
    assert (
        result.stop == "attempts-exhausted" and result.attempts == 3 and result.failed
    )
    assert len(script.sleeps) == 2
    assert [kind for kind, _ in script.failures] == [TRANSIENT] * 3


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (
            NotificationError("KNMI MQTT authentication rejected the connection."),
            PERMANENT,
        ),
        (ReceiptError("The archive is busy."), LOCAL),
    ],
)
def test_permanent_and_local_failures_never_reconnect(
    error: NotificationError, kind: str
) -> None:
    script = Script(error, connected())
    result = script.run(SessionBudget(seconds=600))
    assert (result.attempts, result.stop, script.sleeps) == (1, kind, [])
    assert script.failures == [(kind, 1)] and len(script.steps) == 1 and result.failed


def test_a_wait_that_cannot_finish_in_the_runtime_stops_the_session() -> None:
    script = Script(TransientError("down"), connected())
    result = script.run(SessionBudget(seconds=3))
    assert result.stop == "out-of-time" and script.sleeps == []


def test_deliveries_and_runtime_carry_across_a_reconnect_and_useful_reception_resets_backoff() -> (
    None
):
    script = Script(
        lost_after_connect(deliveries=2),
        lost_after_connect(present=True, deliveries=1),
        connected(present=True, deliveries=1, end="message_limit"),
    )
    result = script.run(SessionBudget(seconds=600, messages=5))
    assert result.delivered == 4 and result.resumed == [True, True, True]
    assert [limit.messages for limit in script.limits] == [5, 3, 2]
    assert script.limits[1].seconds < 600
    # Each failure followed a durable delivery, so the delay stays at the first step.
    assert [count for _, count in script.failures] == [1, 1]
    assert all(4 <= delay <= 6 for delay in script.sleeps)


def test_immediate_disconnects_escalate_after_connack_until_the_attempt_limit() -> None:
    script = Script(*[lost_after_connect()] * 4)
    result = script.run(SessionBudget(connections=4))
    assert result.stop == "attempts-exhausted" and result.resumed == [True] * 4
    assert script.failures == [(TRANSIENT, count) for count in range(1, 5)]
    for delay, base in zip(script.sleeps, (5, 10, 20), strict=True):
        assert base * 0.8 <= delay <= base * 1.2


@pytest.mark.parametrize("useful_delivery", [False, True])
def test_connection_stability_or_durable_reception_resets_escalated_backoff(
    useful_delivery: bool,
) -> None:
    def progressed(emit: Emit) -> None:
        emit({"status": "connected", "session_present": True})
        emit({"status": "resumed"})
        if useful_delivery:
            emit({"status": "duplicate", "qos": 1})
        else:
            script.clock += 60
        raise TransientError("test disconnect")

    script = Script(lost_after_connect(), lost_after_connect(), progressed, connected())
    assert script.run(SessionBudget()).stop == "timed_out"
    assert script.failures == [(TRANSIENT, 1), (TRANSIENT, 2), (TRANSIENT, 1)]


def test_the_message_limit_ends_reception_after_a_failed_attempt_delivered_enough() -> (
    None
):
    script = Script(lost_after_connect(deliveries=3), connected())
    result = script.run(SessionBudget(seconds=600, messages=3))
    assert (
        result.stop == "message_limit"
        and result.attempts == 1
        and len(script.steps) == 1
    )


def test_cancellation_during_a_wait_or_a_clean_interrupt_stops_cleanly() -> None:
    class Cancelled(Script):
        def sleep(self, seconds: float) -> None:
            raise KeyboardInterrupt

    script = Cancelled(TransientError("down"))
    assert script.run(SessionBudget(seconds=600)).stop == "interrupted"
    assert (
        Script(connected(end="interrupted")).run(SessionBudget(seconds=60)).stop
        == "interrupted"
    )


@pytest.mark.parametrize(
    "limits",
    [
        {"seconds": 0},
        {"seconds": 3601},
        {"messages": 0},
        {"connections": 11},
        {"requests": 0},
        {"idle_wait": 601},
    ],
)
def test_session_limits_are_validated(limits: dict[str, int]) -> None:
    with pytest.raises(SessionBudgetError):
        SessionBudget(**limits)


# Acquisition within a session


@pytest.fixture
def archive(tmp_path: Path) -> ObservationArchive:
    store = ObservationArchive(tmp_path / "session.sqlite3")
    store.initialize()
    return store


def tick_event(valid: datetime) -> ProviderEvent:
    import hashlib

    return ProviderEvent(
        SOURCE,
        hashlib.sha256(f"c-{valid}".encode()).hexdigest(),
        "created",
        f"KMDS__OPER_P___10M_OBS_L2_{valid:%Y%m%d%H%M}.nc",
        valid - knmi_edr.HISTORY_STEP,
        valid,
        None,
    )


class FakeTime:
    def __init__(self, now: datetime) -> None:
        self.now = now
        self.sleeps: list[float] = []
        self.elapsed = 0.0

    def __call__(self) -> datetime:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += timedelta(seconds=seconds)
        self.elapsed += seconds

    def monotonic(self) -> float:
        return self.elapsed


def respond(claim: Claim) -> TickAcquisition:
    from habiwise.weather_observations import ObservationQuality, WeatherObservation

    group = claim.group
    station = StationIdentity(knmi_edr.PROVIDER, group.station_id)
    return TickAcquisition(
        station,
        knmi_edr.COLLECTION,
        knmi_edr.DATASET_VERSION,
        claim.attempted_at,
        tuple(
            WeatherObservation(
                station,
                knmi_refresh.PARAMETERS[name],
                1.0,
                item.valid_at,
                claim.attempted_at,
                quality=ObservationQuality.UNKNOWN,
            )
            for item in group.items
            for name in group.parameters
        ),
        frozenset(item.valid_at for item in group.items),
    )


def test_acquisition_waits_for_coalescing_work_within_the_idle_limit_then_stops(
    archive: ObservationArchive,
) -> None:
    selection = knmi_refresh.scopes(["A"], ["ta", "ff"])
    archive.record_event(tick_event(TICK), NOW, selection, EVENTS)
    clock = FakeTime(NOW)
    result = acquire_within_budget(
        archive,
        EVENTS,
        GATE,
        knmi_refresh.variables,
        respond,
        SessionBudget(requests=3, idle_wait=120),
        clock=clock,
        sleep=clock.sleep,
    )
    assert result.requests == 1 and 60 <= result.waited <= 62
    assert result.stopped is not None and result.stopped.decision == "idle"
    assert len(clock.sleeps) == 1  # one bounded wait, no polling loop


def test_acquisition_does_not_wait_longer_than_the_idle_limit(
    archive: ObservationArchive,
) -> None:
    archive.record_event(
        tick_event(TICK), NOW, knmi_refresh.scopes(["A"], ["ta"]), EVENTS
    )
    clock = FakeTime(NOW)
    result = acquire_within_budget(
        archive,
        EVENTS,
        GATE,
        knmi_refresh.variables,
        respond,
        SessionBudget(requests=3, idle_wait=30),
        clock=clock,
        sleep=clock.sleep,
    )
    assert result.requests == 0 and clock.sleeps == []
    assert result.stopped is not None and result.stopped.next_due is not None


@pytest.mark.parametrize("due_seconds", [-1, 0, 1])
def test_acquisition_stops_without_spinning_or_exceeding_remaining_idle_budget(
    archive: ObservationArchive, monkeypatch: pytest.MonkeyPatch, due_seconds: int
) -> None:
    clock = FakeTime(NOW)
    due = NOW + timedelta(seconds=due_seconds)
    cycles = 0

    def idle(*args: object, **kwargs: object) -> CycleResult:
        nonlocal cycles
        cycles += 1
        return CycleResult(0, (), ClaimResult("idle", next_due=due), 0)

    monkeypatch.setattr("habiwise.collection_session.run_cycle", idle)
    result = acquire_within_budget(
        archive,
        EVENTS,
        GATE,
        knmi_refresh.variables,
        respond,
        SessionBudget(idle_wait=1),
        clock=clock,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    assert result.waited == sum(clock.sleeps) <= 1
    assert cycles <= 2
    assert clock.sleeps == ([1] if due_seconds == 1 else [])


def test_acquisition_charges_monotonic_sleep_elapsed_to_later_waits(
    archive: ObservationArchive, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = FakeTime(NOW)
    due_times = iter((NOW + timedelta(seconds=4), NOW + timedelta(seconds=7)))

    def idle(*args: object, **kwargs: object) -> CycleResult:
        return CycleResult(0, (), ClaimResult("idle", next_due=next(due_times)), 0)

    def sleep(seconds: float) -> None:
        clock.sleep(seconds)
        clock.elapsed += 1  # Scheduling delay or wall clock adjustment.

    monkeypatch.setattr("habiwise.collection_session.run_cycle", idle)
    result = acquire_within_budget(
        archive,
        EVENTS,
        GATE,
        knmi_refresh.variables,
        respond,
        SessionBudget(idle_wait=7),
        clock=clock,
        sleep=sleep,
        monotonic=clock.monotonic,
    )
    assert result.waited == 5 and clock.sleeps == [4]


@pytest.mark.parametrize(
    "credential_env", [knmi_edr.API_KEY_ENV, knmi_notifications.API_KEY_ENV]
)
@pytest.mark.parametrize(
    "command",
    [
        ("recover-knmi",),
        ("recover-knmi", "--admit"),
        ("collect-knmi",),
        ("collect-knmi", "--live"),
        ("collect-knmi", "--execute"),
        ("collect-knmi", "--live", "--execute"),
    ],
)
def test_credentials_in_station_ids_are_rejected_before_output_or_archive_access(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    credential_env: str,
    command: tuple[str, ...],
) -> None:
    secret = "dummy-key-for-station-regression"
    monkeypatch.setenv(credential_env, secret)
    path = tmp_path / "existing.sqlite3"
    archive = ObservationArchive(path)
    archive.initialize()
    before = path.read_bytes()
    for database in (path, tmp_path / "missing.sqlite3"):
        assert (
            observation_archive_cli.main(
                [
                    "--database",
                    str(database),
                    *command,
                    "--station",
                    f"prefix-{secret}-suffix",
                    "--parameters",
                    "ta",
                ]
            )
            == 2
        )
        output = capsys.readouterr()
        assert "station options" in output.err
        assert output.out == "" and secret not in output.err
    assert path.read_bytes() == before and secret.encode() not in before
    assert not (tmp_path / "missing.sqlite3").exists()


def test_acquisition_with_nothing_pending_ends_immediately(
    archive: ObservationArchive,
) -> None:
    clock = FakeTime(NOW)
    result = acquire_within_budget(
        archive,
        EVENTS,
        GATE,
        knmi_refresh.variables,
        respond,
        SessionBudget(),
        clock=clock,
        sleep=clock.sleep,
    )
    assert (result.requests, result.waited, clock.sleeps) == (0, 0.0, [])


def test_the_request_budget_bounds_a_session(archive: ObservationArchive) -> None:
    selection = knmi_refresh.scopes(["A", "B", "C"], ["ta"])
    archive.record_event(
        tick_event(TICK), NOW - timedelta(minutes=5), selection, EVENTS
    )
    clock = FakeTime(NOW)
    calls: list[str] = []

    def counted(claim: Claim) -> TickAcquisition:
        calls.append(claim.group.station_id)
        return respond(claim)

    result = acquire_within_budget(
        archive,
        EVENTS,
        GATE,
        knmi_refresh.variables,
        counted,
        SessionBudget(requests=2, idle_wait=0),
        clock=clock,
        sleep=clock.sleep,
    )
    assert result.requests == 2 and len(calls) == 2
    assert len(archive.pending_work(10)) == 1
    assert all(delay <= 10 for delay in clock.sleeps)  # only source spacing


# Command line


def test_collect_preview_is_offline_and_creates_no_archive(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "none.sqlite3"
    command = [
        *("--database", str(path), "collect-knmi"),
        *("--station", "0-20000-0-06249", "--parameters", "ta,ff"),
    ]
    assert observation_archive_cli.main(command) == 0
    output = capsys.readouterr().out
    assert "Preview only" in output and "MQTT connections 0" in output
    assert "Permanent failures never reconnect" in output
    assert not path.exists()


def test_recover_preview_then_admit_through_the_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "recover.sqlite3"
    base = ["--database", str(path)]
    selection = ["--station", "0-20000-0-06249", "--parameters", "ta,ff"]
    assert observation_archive_cli.main([*base, "recover-knmi", *selection]) == 0
    assert "No archive yet" in capsys.readouterr().out and not path.exists()
    since = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    admit = [*base, "recover-knmi", *selection, "--since", since]
    assert observation_archive_cli.main([*admit, "--admit"]) == 0
    out = capsys.readouterr().out
    assert (
        "Provider requests 0  MQTT connections 0" in out
        and "Recovery work admitted" in out
    )
    assert observation_archive_cli.main([*admit]) == 0
    preview = capsys.readouterr().out
    assert "Preview only" in preview and "Already pending" in preview
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT COUNT(*) FROM notification_events").fetchone() == (0,)
        assert db.execute(
            "SELECT DISTINCT motivation FROM notification_work"
        ).fetchall() == [("recovery",)]
    assert observation_archive_cli.main([*base, "event-status"]) == 0
    status = capsys.readouterr().out
    assert "Recovery scope" in status and "recovery" in status


def test_recover_rejects_unsafe_options(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "x.sqlite3"
    base = [
        "--database",
        str(path),
        "recover-knmi",
        "--station",
        "A",
        "--parameters",
        "ta",
    ]
    assert observation_archive_cli.main([*base, "--clear-unresolved"]) == 2
    assert observation_archive_cli.main([*base, "--sweep-hours", "500"]) == 2
    assert not path.exists()
    capsys.readouterr()


# End-to-end session through the command line with fakes for MQTT and EDR


@pytest.fixture
def session_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, FakeTime, list[str]]:
    from types import SimpleNamespace

    from habiwise import _recovery_cli

    clock = FakeTime(NOW)
    monkeypatch.setattr(_recovery_cli, "_utc_now", clock)
    monkeypatch.setattr(_recovery_cli, "time", SimpleNamespace(sleep=clock.sleep))
    monkeypatch.setenv(knmi_notifications.API_KEY_ENV, "fictional-notification-key")
    monkeypatch.setenv(knmi_edr.API_KEY_ENV, "fictional-edr-key")
    requested: list[str] = []

    def acquire(claim: Claim) -> TickAcquisition:
        requested.append(
            f"{claim.group.station_id} {claim.group.origin} {len(claim.group.items)}"
        )
        return respond(claim)

    monkeypatch.setattr(knmi_refresh, "acquire_ticks", acquire)
    return tmp_path / "session.sqlite3", clock, requested


def fake_collect(
    monkeypatch: pytest.MonkeyPatch, clock: FakeTime, *behaviours: object
) -> list[int]:
    calls: list[int] = []
    script = list(behaviours)

    def collect(limits, client_id, key, sink, emit):  # type: ignore[no-untyped-def]
        calls.append(limits.messages)
        behaviour = script.pop(0)
        if isinstance(behaviour, Exception):
            raise behaviour
        present = behaviour == "resume"
        sink.connected(present)
        emit({"status": "connected", "session_present": present})
        if not present:
            sink.subscribed()
        receipt = sink.persist(knmi_notifications.provider_event(parsed()), clock())
        emit(
            {
                "status": receipt.outcome,
                "qos": 1,
                "event_type": "created",
                "valid_at": TICK.isoformat(),
                "new_work": receipt.new_work,
                "merged_work": receipt.merged_work,
                "reactivated_work": receipt.reactivated_work,
            }
        )
        emit({"status": "timed_out", "received": 1})

    monkeypatch.setattr(knmi_notifications, "collect", collect)
    return calls


def parsed() -> knmi_notifications.FileNotification:
    return knmi_notifications.FileNotification(
        "created",
        "1.0",
        "fictional/source",
        "id-1",
        None,
        "KMDS__OPER_P___10M_OBS_L2_202612151450.nc",
        TICK - knmi_edr.HISTORY_STEP,
        TICK,
    )


def test_a_session_receives_plans_and_acquires_within_its_limits(
    session_env: tuple[Path, FakeTime, list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path, clock, requested = session_env
    calls = fake_collect(monkeypatch, clock, "new")
    command = [
        *("--database", str(path), "collect-knmi"),
        *("--station", "0-20000-0-06249", "--parameters", "ta,ff"),
        *("--live", "--execute", "--seconds", "30", "--max-messages", "5"),
    ]
    assert observation_archive_cli.main(command) == 0
    output = capsys.readouterr().out
    assert calls == [5]
    assert "Connected  broker session present no" in output
    assert "Provider requests 1" in output and requested == ["0-20000-0-06249 event 1"]
    assert (
        "Reception  connections 1  broker session present no  failures none" in output
    )
    assert "fictional-" not in output
    summary = ObservationArchive(path).collection_summary(SOURCE, clock(), EVENTS)
    assert summary.work == {"completed": 1} and summary.pending_events == 0


def test_a_failed_session_holds_later_sessions_and_durable_reception_clears_the_hold(
    session_env: tuple[Path, FakeTime, list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path, clock, _ = session_env
    calls = fake_collect(
        monkeypatch,
        clock,
        NotificationError("KNMI MQTT authentication rejected the connection."),
        "new",
    )
    command = [
        *("--database", str(path), "collect-knmi"),
        *("--station", "A", "--parameters", "ta"),
        *("--live", "--seconds", "30"),
    ]
    assert observation_archive_cli.main(command) == 1
    first = capsys.readouterr().out
    assert "Connection failed (permanent)" in first and "stopped permanent" in first
    assert observation_archive_cli.main(command) == 0
    held = capsys.readouterr().out
    assert "Reception held until" in held and len(calls) == 1
    clock.now += timedelta(hours=1, minutes=1)
    assert observation_archive_cli.main(command) == 0
    assert len(calls) == 2 and "Reception held" not in capsys.readouterr().out
    session = (
        ObservationArchive(path).collection_summary(SOURCE, clock(), EVENTS).session
    )
    assert session is not None and session.failures == 0 and session.hold_until is None


def test_restarted_collector_keeps_flap_streak_until_reception_makes_progress(
    session_env: tuple[Path, FakeTime, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path, clock, _ = session_env
    disconnects = iter((True, True, False))

    def collect(
        limits: SessionLimits,
        client_id: str,
        api_key: str,
        sink: knmi_notifications.NotificationSink,
        emit: Emit,
    ) -> None:
        sink.connected(True)
        emit({"status": "connected", "session_present": True})
        if next(disconnects):
            raise TransientError("test disconnect")
        emit({"status": "timed_out", "received": 0})

    monkeypatch.setattr(knmi_notifications, "collect", collect)
    command = [
        "--database",
        str(path),
        "collect-knmi",
        "--station",
        "A",
        "--parameters",
        "ta",
        "--live",
        "--seconds",
        "30",
        "--max-connections",
        "1",
    ]
    for exit_code, failures in ((1, 1), (1, 2), (0, 2)):
        assert observation_archive_cli.main(command) == exit_code
        summary = ObservationArchive(path).collection_summary(SOURCE, clock(), EVENTS)
        assert summary.session is not None and summary.session.failures == failures
        clock.now += timedelta(minutes=10)


def test_an_expired_broker_session_triggers_one_bounded_reconciliation(
    session_env: tuple[Path, FakeTime, list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path, clock, requested = session_env
    fake_collect(monkeypatch, clock, "new", "new")
    command = [
        *("--database", str(path), "collect-knmi"),
        *("--station", "A", "--parameters", "ta"),
        *("--live", "--execute", "--seconds", "30"),
    ]
    assert observation_archive_cli.main(command) == 0
    clock.now += timedelta(hours=30)
    assert observation_archive_cli.main(command) == 0
    out = capsys.readouterr().out
    assert "Reconciliation sweep from" in out
    status = ObservationArchive(path).collection_summary(SOURCE, clock(), EVENTS)
    assert status.session is not None and status.session.gap_since is None
    assert any("recovery" in line for line in requested)


# Transactional behaviour


def test_a_failure_while_admitting_leaves_progress_and_work_untouched(
    archive: ObservationArchive,
) -> None:
    selection = knmi_refresh.scopes(["A"], ["ta"])
    since = TICK - timedelta(hours=1)
    with closing(sqlite3.connect(archive.path)) as db, db:
        db.execute(
            """CREATE TRIGGER fail_third BEFORE INSERT ON notification_work
               WHEN (SELECT COUNT(*) FROM notification_work) >= 2
               BEGIN SELECT RAISE(ABORT, 'disk full'); END"""
        )
    with pytest.raises(Exception, match="rejected the batch|failed"):
        archive.plan_recovery(
            selection,
            NOW,
            knmi_refresh.RECOVERY_POLICY,
            EVENTS,
            since=since,
            admit=True,
        )
    with closing(sqlite3.connect(archive.path)) as db:
        assert db.execute("SELECT COUNT(*) FROM notification_work").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM recovery_scopes").fetchone() == (0,)
    with closing(sqlite3.connect(archive.path)) as db, db:
        db.execute("DROP TRIGGER fail_third")
    plan = archive.plan_recovery(
        selection, NOW, knmi_refresh.RECOVERY_POLICY, EVENTS, since=since, admit=True
    )
    assert plan.total == 7


def test_concurrent_recovery_scans_and_receipts_admit_each_tick_once(
    archive: ObservationArchive,
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    selection = knmi_refresh.scopes(["A"], ["ta"])
    ticks = [TICK - knmi_edr.HISTORY_STEP * n for n in range(6)]
    barrier = Barrier(4)

    def scan() -> int:
        barrier.wait()
        for attempt in range(20):
            try:
                result = ObservationArchive(archive.path).plan_recovery(
                    selection,
                    NOW,
                    knmi_refresh.RECOVERY_POLICY,
                    EVENTS,
                    since=min(ticks),
                    admit=True,
                )
                return result.total
            except Exception:  # busy writers retry like the command line would
                continue
        raise AssertionError("never admitted")

    def receive(tick: datetime) -> str:
        barrier.wait()
        for attempt in range(20):
            try:
                return (
                    ObservationArchive(archive.path)
                    .record_event(tick_event(tick), NOW, selection, EVENTS)
                    .outcome
                )
            except Exception:
                continue
        raise AssertionError("never received")

    with ThreadPoolExecutor(4) as pool:
        scans = [pool.submit(scan), pool.submit(scan)]
        receipts = [pool.submit(receive, ticks[0]), pool.submit(receive, ticks[1])]
        admitted = sum(future.result() for future in scans)
        assert {future.result() for future in receipts} == {"new"}
    with closing(sqlite3.connect(archive.path)) as db:
        rows = db.execute(
            "SELECT COUNT(*), COUNT(DISTINCT valid_at) FROM notification_work"
        ).fetchone()
    assert rows == (6, 6)
    assert (
        4 <= admitted <= 6
    )  # ticks received concurrently are reused, never duplicated
