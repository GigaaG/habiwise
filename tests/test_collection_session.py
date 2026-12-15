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
from habiwise.event_collection import Claim, ProviderEvent, TickAcquisition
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


def test_deliveries_and_runtime_carry_across_a_reconnect_and_failures_reset_after_a_connect() -> (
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
    # Each failure followed a successful connection, so the delay stays at the first step.
    assert [count for _, count in script.failures] == [1, 1]
    assert all(4 <= delay <= 6 for delay in script.sleeps)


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

    def __call__(self) -> datetime:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += timedelta(seconds=seconds)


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
