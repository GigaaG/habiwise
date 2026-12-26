"""The network block of the snapshot, and the network source of the home service."""

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from habiwise import home_jobs, network_briefing, network_check
from habiwise.network_health import (
    Check,
    Measurement,
    NetworkConfig,
    Outcome,
    State,
    record_run,
    save_state,
)

T0 = datetime(2026, 1, 5, 6, 0, tzinfo=UTC)
CONFIG = NetworkConfig()


def measure(
    n: int, *, up: bool = True, dns: bool = True, latency: float = 30.0
) -> list[Measurement]:
    t = T0 + timedelta(hours=6 * n)
    out = [
        Measurement(
            Check.REACHABILITY, Outcome.OK if up else Outcome.FAILED, t, "tcp:x"
        ),
        Measurement(Check.CONNECT_FAILURES, Outcome.OK, t, "tcp:x", 0.0 if up else 1.0),
        Measurement(Check.DNS, Outcome.OK if dns else Outcome.FAILED, t, "dns:x"),
    ]
    if up:
        out.append(Measurement(Check.LATENCY, Outcome.OK, t, "tcp:x", latency))
    return out


def state_after(*runs: dict[str, object]) -> tuple[State, datetime]:
    state, now = State(), T0
    for i, kwargs in enumerate(runs):
        now = T0 + timedelta(hours=6 * i)
        record_run(state, measure(i, **kwargs), now, CONFIG)  # type: ignore[arg-type]
    return state, now


def test_never_run_and_old_runs_are_never_a_card() -> None:
    assert network_briefing.build(State(), T0)["provenance"] == "unavailable"
    state, now = state_after({}, {})
    assert (
        network_briefing.build(state, now + timedelta(hours=60))["provenance"]
        == "unavailable"
    )
    down, now = state_after({"up": False}, {"up": False})
    old = network_briefing.build(down, now + timedelta(hours=20))
    assert old["provenance"] == "stale"
    assert old["card"] is None  # an old reading is not the present
    assert old["problems"] == ["internet-unreachable"]


def test_a_healthy_network_has_no_card() -> None:
    state, now = state_after({}, {}, {})
    block = network_briefing.build(state, now)
    assert block["provenance"] == "real"
    assert block["card"] is None and block["problems"] == []


def test_a_lasting_problem_is_one_card_and_critical_first() -> None:
    state, now = state_after({"up": False, "dns": False}, {"up": False, "dns": False})
    block = network_briefing.build(state, now)
    assert block["card"]["kind"] == "problem"
    assert block["card"]["key"] == "internet-unreachable"
    assert block["problems"] == ["internet-unreachable"]
    assert "address" not in json.dumps(block)


def test_two_problems_show_the_worst_and_count_the_rest() -> None:
    state, now = state_after(
        {"dns": False, "latency": 300.0}, {"dns": False, "latency": 300.0}
    )
    card = network_briefing.build(state, now)["card"]
    assert card["more"] == 1


def test_a_solved_problem_is_mentioned_for_a_few_hours_only() -> None:
    state, now = state_after({"dns": False}, {"dns": False}, {})
    solved = network_briefing.build(state, now)["card"]
    assert solved["kind"] == "solved" and solved["key"] == "dns-failing"
    state2, now2 = state_after({"dns": False}, {"dns": False}, {}, {}, {}, {})
    # Solved at hour 12, now hour 30: long past the few hours it is mentioned.
    assert network_briefing.build(state2, now2)["card"] is None


def test_a_check_that_could_not_run_is_listed_not_hidden() -> None:
    state = State()
    run = [Measurement(Check.DNS, Outcome.UNKNOWN, T0, "dns:x"), *measure(0)[:2]]
    record_run(state, run, T0, CONFIG)
    assert network_briefing.build(state, T0)["unknown"] == ["dns"]


def test_an_unreadable_state_file_is_unavailable(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    path.write_text("{")
    assert network_briefing.from_file(path, T0)["reason"] == "unreadable"
    assert network_briefing.from_file(tmp_path / "none.json", T0)["reason"] == "not-run"


# -- the home service -------------------------------------------------------


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HABIWISE_CREDENTIALS_FILE", str(tmp_path / ".local.env"))
    monkeypatch.setenv("HABIWISE_ZONNEPLAN_STATE", str(tmp_path / "zp.json"))


def names(home: Path) -> list[str]:
    return [job.name for job in home_jobs.build_jobs(home)]


def test_network_is_off_until_switched_on_and_runs_every_six_hours(
    tmp_path: Path,
) -> None:
    (tmp_path / home_jobs.HOUSEHOLD).write_text("[home]\n")
    assert "network" not in names(tmp_path)
    home_jobs.write_enabled(tmp_path, "network", True)
    assert "network" in names(tmp_path)
    assert home_jobs.EVERY["network"] == timedelta(hours=6)
    home_jobs.write_enabled(tmp_path, "network", False)
    assert "network" not in names(tmp_path)


def test_the_service_job_measures_and_the_snapshot_carries_the_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / home_jobs.HOUSEHOLD).write_text(
        '[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n'
        "[home.coordinates]\nlatitude = 52.1\nlongitude = 5.2\n"
    )
    home_jobs.write_enabled(tmp_path, "network", True)

    class Down:
        def measure(self, config: NetworkConfig, now: datetime) -> list[Measurement]:
            return [replace(m, time=now) for m in measure(0, up=False, dns=False)]

    monkeypatch.setattr(network_check, "StandardProbe", Down)
    jobs = {job.name: job for job in home_jobs.build_jobs(tmp_path)}
    assert jobs["network"].run()[0] == 0
    assert (tmp_path / home_jobs.DATA / network_briefing.STATE_NAME).is_file()
    assert jobs["snapshot"].run()[0] == 0
    snapshot: dict[str, dict[str, object]] = json.loads(
        (tmp_path / home_jobs.DATA / "live.local.json").read_text()
    )
    # One run is not yet a lasting problem: the block exists and shows no card.
    assert snapshot["network"]["provenance"] == "real"
    assert snapshot["network"]["card"] is None


def test_settings_describe_what_is_measured_and_found(tmp_path: Path) -> None:
    (tmp_path / home_jobs.HOUSEHOLD).write_text("[home]\n")
    home_jobs.write_enabled(tmp_path, "network", True)
    state, now = state_after({"dns": False}, {"dns": False})
    save_state(state, tmp_path / home_jobs.DATA / network_briefing.STATE_NAME)
    entry = next(
        e for e in home_jobs.describe(tmp_path, [], now) if e["id"] == "network"
    )
    detail: dict[str, object] = entry["network"]  # type: ignore[assignment]
    assert detail["targets"] == list(NetworkConfig().targets)
    assert detail["problems"] == ["dns-failing"]


def test_no_internet_is_one_message_not_one_alarm_per_source(tmp_path: Path) -> None:
    (tmp_path / home_jobs.HOUSEHOLD).write_text("[home]\n")
    home_jobs.write_enabled(tmp_path, "network", True)
    down: dict[str, object] = {"up": False, "dns": False}
    state, now = state_after(down, down)
    save_state(state, tmp_path / home_jobs.DATA / network_briefing.STATE_NAME)
    failing = [
        {
            "name": "weather",
            "lastRun": now.isoformat(),
            "ok": False,
            "failures": 2,
            "next": now.isoformat(),
            "message": "Open-Meteo could not be reached.",
        },
        {
            "name": "network",
            "lastRun": now.isoformat(),
            "ok": True,
            "failures": 0,
            "next": now.isoformat(),
            "message": "",
        },
    ]
    entries = {e["id"]: e for e in home_jobs.describe(tmp_path, failing, now)}
    assert entries["weather"]["state"] == "offline"
    assert "reason" not in entries["weather"]
    # With a working internet the same failure stays a real problem of that source.
    state_ok, now_ok = state_after({}, {})
    save_state(state_ok, tmp_path / home_jobs.DATA / network_briefing.STATE_NAME)
    entries = {e["id"]: e for e in home_jobs.describe(tmp_path, failing, now_ok)}
    assert entries["weather"]["state"] == "problem"


# -- several sources losing their connection start a check at once --------------


def test_two_sources_without_connection_start_a_network_check_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from habiwise.runtime import Job, Scheduler

    (tmp_path / home_jobs.HOUSEHOLD).write_text("[home]\n")
    home_jobs.write_enabled(tmp_path, "network", True)
    clock = [T0]
    results: dict[str, tuple[int, str]] = {
        "weather": (1, "Open-Meteo could not be reached."),
        "news": (1, "Connection refused"),
    }

    def failing(name: str) -> Callable[[], tuple[int, str]]:
        return lambda: results[name]

    jobs = [Job(n, timedelta(hours=1), failing(n)) for n in ("weather", "news")]
    ran: list[bool] = []

    def measure() -> tuple[int, str]:
        ran.append(True)
        return 0, ""

    jobs.append(Job("network", timedelta(hours=6), measure))
    scheduler = Scheduler(
        jobs, clock=lambda: clock[0], watch=home_jobs.ConnectionWatch(tmp_path)
    )
    scheduler.run_due()  # first run of everything: network job runs once at start
    ran.clear()
    # Both sources fail again later; the network job is not due for hours.
    clock[0] = T0 + timedelta(hours=2)
    scheduler.states["network"].due = T0 + timedelta(hours=6)
    scheduler.run_due()
    assert ran == [True]  # started early, by the two failures
    assert (tmp_path / home_jobs.DATA / "network-recheck").is_file()


def test_one_source_a_key_error_or_the_floor_start_nothing(tmp_path: Path) -> None:
    from habiwise.runtime import Job, Scheduler

    watch = home_jobs.ConnectionWatch(tmp_path)
    jobs = [
        Job(n, timedelta(hours=1), lambda: (1, ""))
        for n in ("weather", "news", "network")
    ]
    scheduler = Scheduler(jobs, clock=lambda: T0)
    later = T0 + timedelta(hours=5)
    scheduler.states["network"].due = T0 + timedelta(hours=6)
    watch(scheduler, "weather", 1, "could not be reached", later)  # one source only
    watch(scheduler, "news", 1, "401 unauthorized key", later)  # not a connection error
    assert scheduler.states["network"].due == T0 + timedelta(hours=6)
    watch(scheduler, "news", 1, "connection refused", later)  # second source
    assert scheduler.states["network"].due == later
    scheduler.states["network"].due = T0 + timedelta(hours=6)
    watch(scheduler, "weather", 1, "could not be reached", later + timedelta(minutes=5))
    assert scheduler.states["network"].due == T0 + timedelta(
        hours=6
    )  # within the floor
    watch(
        scheduler, "weather", 1, "could not be reached", later + timedelta(minutes=11)
    )
    assert scheduler.states["network"].due == later + timedelta(minutes=11)
