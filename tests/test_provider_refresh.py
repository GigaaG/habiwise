import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from habiwise import knmi_edr, knmi_refresh, observation_archive_cli, provider_refresh
from habiwise.home import Coordinates
from habiwise.observation_archive import (
    ArchiveError,
    HistoricalChunk,
    ObservationArchive,
)
from habiwise.provider_refresh import (
    Acquisition,
    AcquisitionFailure,
    RefreshCompletion,
    RefreshScope,
    RefreshWriteError,
    inspect,
    run_cycle,
)
from habiwise.weather import WeatherVariable
from habiwise.weather_observations import WeatherObservation, WeatherStation

NOW = datetime(2026, 12, 15, 12, tzinfo=UTC)
POLICY = knmi_refresh.POLICY


@dataclass
class Clock:
    now: datetime = NOW

    def __call__(self) -> datetime:
        return self.now

    def advance(self, *, minutes: int = 0, seconds: int = 0) -> None:
        self.now += timedelta(minutes=minutes, seconds=seconds)


@pytest.fixture
def archive(tmp_path: Path) -> ObservationArchive:
    store = ObservationArchive(tmp_path / "weather.sqlite3")
    store.initialize()
    return store


def reading(scope: RefreshScope, now: datetime, age: int = 10) -> Acquisition:
    station = WeatherStation(scope.station, "Example station", Coordinates(52, 5))
    value = WeatherObservation(
        station=scope.station,
        variable=WeatherVariable.TEMPERATURE,
        value=0,
        valid_at=now - timedelta(minutes=age),
        retrieved_at=now,
    )
    return Acquisition(now, station, (value,))


def test_refresh_writes_once_and_reuses_fresh_archive_after_reopen(
    archive: ObservationArchive,
) -> None:
    (scope,) = knmi_refresh.scopes(["fictional-station"], ["ta"])
    calls = []

    def acquire(selected: RefreshScope) -> Acquisition:
        calls.append(selected)
        return reading(selected, NOW)

    (first,) = run_cycle(
        archive, (scope,), knmi_refresh.POLICY, acquire, clock=lambda: NOW
    )
    (repeat,) = run_cycle(
        ObservationArchive(archive.path),
        (scope,),
        knmi_refresh.POLICY,
        acquire,
        clock=lambda: NOW,
    )
    assert first.decision == "stored"
    assert repeat.decision == "fresh"
    assert repeat.freshness == "fresh"
    assert repeat.last_response == NOW
    assert calls == [scope]


def test_canonical_scope_and_partial_coverage_share_station_spacing(
    archive: ObservationArchive,
) -> None:
    scopes = knmi_refresh.scopes(["B", "A", "B"], ["ta", "ff"])
    assert scopes == knmi_refresh.scopes(["A", "B"], ["ff", "ta"])
    (scope,) = knmi_refresh.scopes(["A"], ["ff", "ta"])
    (subset,) = knmi_refresh.scopes(["A"], ["ta"])
    (different,) = knmi_refresh.scopes(["A"], ["dd"])
    clock = Clock()
    calls = []

    def acquire(selected: RefreshScope) -> Acquisition:
        calls.append(selected)
        return reading(selected, clock())

    (result,) = run_cycle(archive, (scope,), POLICY, acquire, clock=clock)
    assert (result.decision, result.freshness) == ("stored", "delayed")
    assert result.state.readings[0] is None
    replay, changed = run_cycle(
        ObservationArchive(archive.path),
        (subset, different),
        POLICY,
        acquire,
        clock=clock,
    )
    assert (replay.decision, changed.decision) == ("fresh", "spacing")
    assert changed.next_request == NOW + POLICY.station_interval
    assert calls == [scope]


def test_cross_process_refresh_deduplicates_an_active_reservation(
    archive: ObservationArchive,
) -> None:
    (scope,) = knmi_refresh.scopes(["A"], ["ta", "ff"])

    def acquire(selected: RefreshScope) -> Acquisition:
        child = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys\n"
                "from datetime import datetime\n"
                "from habiwise.knmi_refresh import POLICY, scopes\n"
                "from habiwise.observation_archive import ObservationArchive\n"
                "from habiwise.provider_refresh import run_cycle\n"
                "def unexpected(scope):\n"
                "    raise AssertionError('duplicate provider request')\n"
                "rows = run_cycle(ObservationArchive(sys.argv[1]), scopes(['A'], ['ff','ta']),"
                " POLICY, unexpected, clock=lambda: datetime.fromisoformat(sys.argv[2]))\n"
                "print(rows[0].decision, rows[0].attempted)\n",
                str(archive.path),
                NOW.isoformat(),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert child.stdout.strip() == "in-progress False"
        return reading(selected, NOW)

    (result,) = run_cycle(archive, (scope,), POLICY, acquire, clock=lambda: NOW)
    assert result.decision == "stored"
    assert archive.lightweight_stats().observations == 1


def test_expired_reservation_cannot_complete_after_another_station_claims_source(
    archive: ObservationArchive,
) -> None:
    a, b = knmi_refresh.scopes(["A", "B"], ["ta"])
    assert archive.reserve_refresh(a, NOW, POLICY).decision == "reserved"
    restarted_at = NOW + POLICY.reservation_time
    assert archive.reserve_refresh(b, restarted_at, POLICY).decision == "reserved"
    with pytest.raises(RefreshWriteError, match="superseded"):
        archive.finish_refresh(
            a, NOW, RefreshCompletion("stored", "ok", response_at=NOW), reading(a, NOW)
        )
    a_status, b_status = inspect(archive, (a, b), POLICY, now=restarted_at)
    assert (
        a_status.last_result == "interrupted" and b_status.last_result == "in-progress"
    )
    assert archive.lightweight_stats().observations == 0


@pytest.mark.parametrize(
    "age, freshness", [(15, "fresh"), (16, "delayed"), (30, "delayed"), (31, "stale")]
)
def test_freshness_uses_validity_even_on_a_newly_retrieved_response(
    archive: ObservationArchive, age: int, freshness: str
) -> None:
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    (result,) = run_cycle(
        archive,
        (scope,),
        POLICY,
        lambda item: reading(item, NOW, age),
        clock=lambda: NOW,
    )
    assert (result.freshness, result.source_health) == (freshness, "ok")
    assert result.last_response == NOW


@pytest.mark.parametrize("failure", [False, True])
def test_stale_data_triggers_refresh_and_remains_available_after_empty_or_failure(
    archive: ObservationArchive, failure: bool
) -> None:
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    original = reading(scope, NOW, age=31)
    assert original.station is not None
    archive.ingest((original.station,), original.observations, station_retrieved_at=NOW)
    clock = Clock()
    clock.advance(minutes=1)

    def acquire(selected: RefreshScope) -> Acquisition:
        assert selected == scope
        if failure:
            raise AcquisitionFailure("network-error", source_wide=True)
        return Acquisition(clock(), None, ())

    (result,) = run_cycle(archive, (scope,), POLICY, acquire, clock=clock)
    assert result.attempted
    assert result.freshness == "stale"
    assert result.decision == ("network-error" if failure else "empty")
    assert result.last_response == (None if failure else clock())
    assert (
        archive.query_observations(scope.station)[0].observation
        == original.observations[0]
    )


def test_empty_first_response_and_interruption_preserve_restart_gates(
    archive: ObservationArchive,
) -> None:
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    clock = Clock()
    calls = 0

    def acquire(_: RefreshScope) -> Acquisition:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise KeyboardInterrupt
        return Acquisition(clock(), None, ())

    with pytest.raises(KeyboardInterrupt):
        run_cycle(archive, (scope,), POLICY, acquire, clock=clock)
    reopened = ObservationArchive(archive.path)
    (pending,) = inspect(reopened, (scope,), POLICY, now=clock())
    assert (pending.last_result, pending.decision) == ("in-progress", "in-progress")
    clock.advance(minutes=2)
    (interrupted,) = run_cycle(reopened, (scope,), POLICY, acquire, clock=clock)
    assert (interrupted.last_result, interrupted.decision) == ("interrupted", "spacing")
    assert interrupted.last_response is None
    clock.advance(minutes=8)
    (empty,) = run_cycle(reopened, (scope,), POLICY, acquire, clock=clock)
    assert (empty.decision, empty.freshness, empty.source_health) == (
        "empty",
        "unavailable",
        "ok",
    )
    assert empty.last_response == clock()
    assert calls == 2


@pytest.mark.parametrize("absolute", [True, False])
def test_rate_limit_blocks_other_stations_and_honors_long_retry_after(
    archive: ObservationArchive, absolute: bool
) -> None:
    scopes = knmi_refresh.scopes(["A", "B"], ["ta"])
    clock = Clock()
    calls: list[RefreshScope] = []
    delay = timedelta(minutes=75)

    def acquire(scope: RefreshScope) -> Acquisition:
        calls.append(scope)
        raise AcquisitionFailure(
            "rate-limited",
            source_wide=True,
            retry_after=clock() + delay if absolute else delay,
        )

    exceeded, deferred = run_cycle(archive, scopes, POLICY, acquire, clock=clock)
    assert exceeded.attempted and not deferred.attempted
    assert deferred.decision == "rate-limited"
    assert deferred.next_request == NOW + delay
    clock.advance(minutes=74)
    assert all(
        row.decision == "rate-limited"
        for row in run_cycle(
            ObservationArchive(archive.path), scopes, POLICY, acquire, clock=clock
        )
    )
    assert calls == [scopes[0]]
    clock.advance(minutes=1)
    run_cycle(archive, scopes, POLICY, acquire, clock=clock)
    assert calls == [scopes[0], scopes[1]]


def test_transient_backoff_grows_to_cap_and_success_resets_it(
    archive: ObservationArchive,
) -> None:
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    clock = Clock()
    calls = 0

    def acquire(_: RefreshScope) -> Acquisition:
        nonlocal calls
        calls += 1
        if calls <= 5 or calls == 7:
            raise AcquisitionFailure("timeout", source_wide=True)
        return Acquisition(clock(), None, ())

    for delay in (10, 20, 40, 60, 60):
        (failure,) = run_cycle(archive, (scope,), POLICY, acquire, clock=clock)
        assert failure.next_request == clock() + timedelta(minutes=delay)
        clock.advance(minutes=delay - 1)
        (deferred,) = run_cycle(archive, (scope,), POLICY, acquire, clock=clock)
        assert deferred.decision == "backoff" and not deferred.attempted
        clock.advance(minutes=1)
    (success,) = run_cycle(archive, (scope,), POLICY, acquire, clock=clock)
    assert success.decision == "empty"
    clock.advance(minutes=10)
    (failure,) = run_cycle(archive, (scope,), POLICY, acquire, clock=clock)
    assert failure.next_request == clock() + timedelta(minutes=10)
    assert calls == 7


def test_source_failure_is_visible_while_another_station_is_fresh(
    archive: ObservationArchive,
) -> None:
    cached, missing = knmi_refresh.scopes(["A", "B"], ["ta"])
    previous = reading(cached, NOW)
    assert previous.station is not None
    archive.ingest((previous.station,), previous.observations, station_retrieved_at=NOW)

    def acquire(selected: RefreshScope) -> Acquisition:
        assert selected == missing
        raise AcquisitionFailure("rate-limited", source_wide=True)

    a, b = run_cycle(archive, (cached, missing), POLICY, acquire, clock=lambda: NOW)
    assert (a.decision, a.freshness, a.source_health) == (
        "fresh",
        "fresh",
        "rate-limited",
    )
    assert (b.decision, b.freshness, b.source_health) == (
        "rate-limited",
        "unavailable",
        "rate-limited",
    )


def test_request_spacing_mixed_results_budget_and_fair_station_order(
    archive: ObservationArchive,
) -> None:
    scopes = knmi_refresh.scopes(["D", "C", "B", "A"], ["ta"])
    clock = Clock()
    calls: list[str] = []

    def acquire(scope: RefreshScope) -> Acquisition:
        name = scope.station.station_id
        calls.append(name)
        if name == "A" and len(calls) == 1:
            return Acquisition(clock(), None, ())
        if name == "C":
            clock.advance(seconds=10)
            raise AcquisitionFailure("http-error")
        result = reading(scope, clock())
        clock.advance(seconds=10)
        return result

    first = run_cycle(archive, scopes, POLICY, acquire, clock=clock)
    assert [row.decision for row in first] == ["empty", "spacing", "spacing", "spacing"]
    assert calls == ["A"]
    clock.advance(seconds=10)
    mixed = run_cycle(
        archive, scopes, replace(POLICY, request_budget=2), acquire, clock=clock
    )
    assert [row.decision for row in mixed] == [
        "spacing",
        "stored",
        "http-error",
        "budget",
    ]
    assert calls == ["A", "B", "C"]
    run_cycle(archive, scopes, POLICY, acquire, clock=clock)
    assert calls == ["A", "B", "C", "D"]


def test_archive_error_rolls_back_observations_and_records_response(
    archive: ObservationArchive,
) -> None:
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    with closing(sqlite3.connect(archive.path)) as db, db:
        db.execute(
            """CREATE TRIGGER reject_refresh BEFORE INSERT ON observation_retrievals
               BEGIN SELECT RAISE(ABORT, 'private response text'); END"""
        )
    (result,) = run_cycle(
        archive, (scope,), POLICY, lambda item: reading(item, NOW), clock=lambda: NOW
    )
    assert result.decision == "archive-error"
    assert (result.last_response, result.freshness) == (NOW, "unavailable")
    assert archive.lightweight_stats().observations == 0
    assert archive.list_stations() == []
    (reopened,) = inspect(ObservationArchive(archive.path), (scope,), POLICY, now=NOW)
    assert reopened.last_result == "archive-error"


def test_historical_availability_and_live_revisions_feed_refresh(
    archive: ObservationArchive,
) -> None:
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    acquired = reading(scope, NOW)
    (obs,) = acquired.observations
    imported = NOW + timedelta(minutes=1)
    chunk = HistoricalChunk(
        knmi_edr.COLLECTION,
        knmi_edr.DATASET_VERSION,
        scope.station,
        obs.valid_at,
        NOW,
        scope.parameters,
    )
    archive.import_chunk(
        chunk, (replace(obs, retrieved_at=None),), imported_at=imported
    )
    (before,) = inspect(archive, (scope,), POLICY, now=NOW)
    (after,) = inspect(archive, (scope,), POLICY, now=imported)
    assert before.freshness == "unavailable"
    assert after.freshness == "fresh" and after.state.readings[0] is not None
    assert after.state.readings[0].available_at == imported
    rows = archive.query_observations(scope.station)
    assert rows[0].first_retrieved_at is None and rows[0].last_import is not None

    clock = Clock(NOW + timedelta(minutes=6))
    (result,) = run_cycle(
        archive, (scope,), POLICY, lambda item: reading(item, clock(), 16), clock=clock
    )
    assert result.decision == "stored"
    [latest] = archive.query_observations(scope.station)
    assert latest.last_import is None and latest.last_retrieved_at == clock()
    assert archive.list_stations()[0].display_name == "Example station"


def test_historical_import_and_refresh_share_the_source_gate(
    archive: ObservationArchive,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (scope,) = knmi_refresh.scopes(["A"], ["ta"])
    clock = Clock()
    monkeypatch.setattr(observation_archive_cli, "_utc_now", clock)
    monkeypatch.setattr(knmi_edr, "_utc_now", clock)
    monkeypatch.setenv(knmi_edr.API_KEY_ENV, "fictional-key")
    monkeypatch.setattr(time, "sleep", Mock(side_effect=AssertionError("no wait")))
    assert archive.reserve_refresh(scope, NOW, POLICY).decision == "reserved"
    assert archive.reserve_source(scope.source, NOW, POLICY).decision == "in-progress"
    limited = AcquisitionFailure(
        "rate-limited", source_wide=True, retry_after=timedelta(minutes=75)
    )
    archive.finish_refresh(
        scope, NOW, provider_refresh.source_failure(limited, 0, NOW, POLICY)
    )
    fetch = Mock(side_effect=AssertionError("unexpected provider request"))
    monkeypatch.setattr(knmi_edr, "fetch_history", fetch)
    command = [
        *("--database", str(archive.path), "import-knmi", "--station", "A"),
        *("--parameters", "ta", "--start", "2026-12-15T00:00:00Z"),
        *("--end", "2026-12-15T01:00:00Z", "--execute"),
    ]
    assert observation_archive_cli.main(command) == 0
    output = capsys.readouterr().out
    assert "Attempts 0  Processed 0  Skipped 0  Remaining 1" in output
    assert "gate (rate-limited)" in output and "2026-12-15T13:15:00Z" in output
    fetch.assert_not_called()

    clock.advance(minutes=75)
    fetch.side_effect = knmi_edr.KnmiProviderError(
        "private", reason="rate-limited", retry_delay=timedelta(minutes=90)
    )
    assert observation_archive_cli.main(command) == 1
    assert fetch.call_count == 1
    (status,) = inspect(archive, (scope,), POLICY, now=clock())
    assert status.decision == "rate-limited"
    assert status.next_request == clock() + timedelta(minutes=90)


def test_prior_v1_archive_is_preserved_and_rejected(
    archive: ObservationArchive,
) -> None:
    with closing(sqlite3.connect(archive.path)) as db, db:
        db.execute("DROP TABLE refresh_scopes")
        db.execute("DROP TABLE refresh_sources")
        db.execute("DROP INDEX observation_refresh_lookup")
    original = archive.path.read_bytes()
    with pytest.raises(ArchiveError, match="earlier development schema"):
        archive.initialize()
    assert archive.path.read_bytes() == original


def test_cli_preview_status_and_disabled_execution_do_not_acquire(
    archive: ObservationArchive,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def unexpected(_: RefreshScope) -> Acquisition:
        pytest.fail("unexpected provider request")

    monkeypatch.setattr(knmi_refresh, "acquire", unexpected)
    monkeypatch.setenv(knmi_edr.API_KEY_ENV, "private-key-reflection")
    caller_args = ["--database", str(archive.path)]
    selection = ["--station", "station-private-key-reflection", "--parameters", "ta"]
    for command in ("refresh-knmi", "refresh-status"):
        # A station containing the configured key is rejected in every mode.
        assert observation_archive_cli.main(caller_args + [command] + selection) == 2
        captured = capsys.readouterr()
        assert captured.out == "" and "private-key-reflection" not in captured.err
        legitimate = ["--station", "station-a", "--parameters", "ta"]
        assert observation_archive_cli.main(caller_args + [command] + legitimate) == 0
        out = capsys.readouterr().out
        assert "Provider requests  0" in out and "decision eligible" in out
        assert "station-a" in out and "private-key-reflection" not in out
    assert (
        observation_archive_cli.main(
            caller_args
            + [
                "refresh-knmi",
                "--execute",
                "--station",
                "private-key-reflection",
                "--parameters",
                "ta",
            ]
        )
        == 2
    )
    assert "private-key-reflection" not in capsys.readouterr().err
    monkeypatch.delenv(knmi_edr.API_KEY_ENV)
    assert (
        observation_archive_cli.main(
            caller_args + ["refresh-knmi", "--execute"] + selection
        )
        == 0
    )
    assert "decision disabled" in capsys.readouterr().out
