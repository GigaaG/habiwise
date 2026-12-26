"""Network health: evaluation, deduplication, recovery, state, probe and redaction."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from habiwise import _credentials
from habiwise.network_check import format_notification, main, run
from habiwise.network_health import (
    Check,
    Measurement,
    NetworkConfig,
    Outcome,
    Severity,
    State,
    is_due,
    load_config,
    load_state,
    record_run,
    redact,
    save_state,
)
from habiwise.network_probe import StandardProbe

T0 = datetime(2026, 1, 5, 6, 0, tzinfo=UTC)
CONFIG = NetworkConfig()


def at(n: int) -> datetime:
    return T0 + timedelta(hours=6 * n)


def run_of(
    n: int,
    *,
    up: bool | None = True,
    latency: float | None = 30.0,
    fail: float | None = 0.0,
    dns: bool | None = True,
) -> list[Measurement]:
    t = at(n)
    out: list[Measurement] = []
    if up is None:
        out.append(Measurement(Check.REACHABILITY, Outcome.UNKNOWN, t, "tcp:x"))
    else:
        out.append(
            Measurement(
                Check.REACHABILITY, Outcome.OK if up else Outcome.FAILED, t, "tcp:x"
            )
        )
    if latency is not None:
        out.append(Measurement(Check.LATENCY, Outcome.OK, t, "tcp:x", latency))
    if fail is not None:
        out.append(Measurement(Check.CONNECT_FAILURES, Outcome.OK, t, "tcp:x", fail))
    if dns is not None:
        out.append(
            Measurement(Check.DNS, Outcome.OK if dns else Outcome.FAILED, t, "dns:x")
        )
    return out


def feed(runs: list[list[Measurement]]) -> tuple[State, list[list[str]]]:
    state, heard = State(), []
    for i, measurements in enumerate(runs):
        due = record_run(state, measurements, at(i), CONFIG)
        heard.append([f"{d.kind}:{d.finding.key}" for d in due])
    return state, heard


def test_healthy_network_is_silent() -> None:
    state, heard = feed([run_of(i) for i in range(6)])
    assert not state.findings
    assert all(not h for h in heard)


def test_single_glitch_is_not_a_finding() -> None:
    state, _ = feed([run_of(0), run_of(1, up=False, latency=None), run_of(2)])
    assert not state.findings


def down(i: int) -> list[Measurement]:
    return run_of(i, up=False, latency=None, fail=1.0, dns=False)


def test_outage_opens_once_then_recovers_once() -> None:
    _, heard = feed([run_of(0), down(1), down(2), down(3), down(4), run_of(5)])
    assert heard[2] == ["opened:internet-unreachable"]
    assert heard[3] == heard[4] == []  # no spam
    assert heard[5] == ["recovered:internet-unreachable"]


def test_unknown_run_is_never_healthy() -> None:
    down = run_of(1, up=False, latency=None, fail=None, dns=None)
    state, _ = feed(
        [run_of(0), down, run_of(2, up=False, latency=None, fail=None, dns=None)]
    )
    assert "internet-unreachable" in state.findings
    unknown = run_of(3, up=None, latency=None, fail=None, dns=None)
    record_run(state, unknown, at(3), CONFIG)
    assert state.findings["internet-unreachable"].recovered is None


def test_unknown_history_does_not_create_a_finding() -> None:
    unknown = [run_of(i, up=None, latency=None, fail=None, dns=None) for i in range(4)]
    state, _ = feed(unknown)
    assert not state.findings


def test_dns_failure_needs_reachable_internet() -> None:
    state, _ = feed([run_of(i, dns=False) for i in range(2)])
    assert state.findings["dns-failing"].severity is Severity.WARNING
    state, _ = feed(
        [run_of(i, up=False, latency=None, fail=1.0, dns=False) for i in range(2)]
    )
    assert "dns-failing" not in state.findings
    assert "internet-unreachable" in state.findings


@pytest.mark.parametrize(
    ("kwargs", "key"),
    [({"latency": 250.0}, "latency-high"), ({"fail": 0.4}, "connections-unstable")],
)
def test_threshold_findings_carry_evidence(kwargs: dict[str, float], key: str) -> None:
    state, heard = feed([run_of(i, **kwargs) for i in range(3)])  # type: ignore[arg-type]
    finding = state.findings[key]
    assert finding.evidence and finding.action
    assert heard[1] == [f"opened:{key}"]
    assert heard[2] == []


def test_failure_evidence_does_not_claim_packet_loss() -> None:
    state, _ = feed([run_of(i, fail=0.4) for i in range(2)])
    assert "not ICMP" in state.findings["connections-unstable"].evidence[0]


def test_slow_trend_is_kept_but_never_notifies() -> None:
    runs = [run_of(i, latency=30.0) for i in range(4)] + [
        run_of(i, latency=60.0) for i in range(4, 7)
    ]
    state, heard = feed(runs)
    assert state.findings["latency-trend"].severity is Severity.INFO
    assert not any(heard)


def test_schedule_follows_interval_and_clock_changes() -> None:
    state = State([run_of(0)])
    assert not is_due(state, at(0) + timedelta(hours=5), CONFIG)
    assert is_due(state, at(1), CONFIG)
    assert is_due(state, at(0) - timedelta(hours=1), CONFIG)  # clock went backwards
    assert is_due(State(), at(0), CONFIG)


def test_history_is_pruned() -> None:
    state = State()
    record_run(state, run_of(0), at(0), CONFIG)
    record_run(state, run_of(100), at(100), CONFIG)
    assert len(state.runs) == 1


def test_state_round_trip_and_redaction(tmp_path: Path) -> None:
    state, _ = feed([run_of(i, latency=250.0) for i in range(2)])
    state.runs[0][0] = Measurement(
        Check.DNS,
        Outcome.FAILED,
        at(0),
        "dns:x",
        detail="no answer from 192.168.1.1 aa:bb:cc:dd:ee:ff",
    )
    path = tmp_path / "state.json"
    save_state(state, path)
    raw = path.read_text()
    assert "192.168" not in raw and "aa:bb" not in raw
    loaded = load_state(path)
    assert loaded.findings.keys() == state.findings.keys()
    assert loaded.last_run == state.last_run


def test_incompatible_state_is_rejected_and_untouched(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"version": 99}))
    with pytest.raises(ValueError, match="left unchanged"):
        load_state(path)
    assert json.loads(path.read_text()) == {"version": 99}


def test_registered_secrets_are_redacted() -> None:
    _credentials.register_secret("s3cret-token-value")
    assert "s3cret" not in redact("login with s3cret-token-value at 10.0.0.1")
    assert "10.0.0" not in redact("login at 10.0.0.1")


def test_config_is_opt_in_and_validated(tmp_path: Path) -> None:
    path = tmp_path / "n.toml"
    path.write_text("[other]\n")
    with pytest.raises(ValueError, match="opt-in"):
        load_config(path)
    for bad in (
        "interval_hours = 1",
        'targets = ["192.0.2.1"]',
        "samples = 1",
        "latency_ms = 1",
    ):
        path.write_text(f"[network]\n{bad}\n")
        with pytest.raises(ValueError):
            load_config(path)
    path.write_text("[network]\n")
    assert load_config(path).interval_hours == 6


def _probe(connect_results: list[bool], resolves: bool = True) -> StandardProbe:
    results = iter(connect_results)
    ticks = iter(x * 0.05 for x in range(1000))

    def connect(host: str, timeout: float) -> None:
        if not next(results):
            raise TimeoutError("timed out")

    def resolve(name: str) -> None:
        if not resolves:
            raise OSError("no such name at 192.168.1.1")

    return StandardProbe(connect, resolve, lambda: next(ticks))


def test_probe_measures_without_network() -> None:
    config = NetworkConfig(targets=("a.example",), samples=4)
    out = _probe([True, False, True, True]).measure(config, T0)
    by = {m.check: m for m in out}
    assert by[Check.REACHABILITY].outcome is Outcome.OK
    assert by[Check.CONNECT_FAILURES].value == 0.25
    assert by[Check.LATENCY].value == pytest.approx(50.0)


def test_probe_reports_total_failure_and_dns_failure_redacted() -> None:
    config = NetworkConfig(targets=("a.example",), samples=3)
    out = _probe([False] * 3, resolves=False).measure(config, T0)
    by = {m.check: m for m in out}
    assert by[Check.REACHABILITY].outcome is Outcome.FAILED
    assert Check.LATENCY not in by
    assert by[Check.DNS].outcome is Outcome.FAILED
    assert "192.168" not in by[Check.DNS].detail


def test_run_skips_when_not_due_and_reports_changes(tmp_path: Path) -> None:
    cfg, state = tmp_path / "n.toml", tmp_path / "s.json"
    cfg.write_text("[network]\nconsecutive_runs = 1\nsamples = 3\n")
    bad = _probe([False] * 30, resolves=False)
    first = run(cfg, state, force=False, probe=bad, now=T0)
    assert [n.finding.key for n in first] == ["internet-unreachable"]
    assert "Action:" in format_notification(first[0])
    assert run(cfg, state, force=False, probe=bad, now=T0 + timedelta(hours=1)) == []
    again = run(cfg, state, force=True, probe=bad, now=T0 + timedelta(hours=2))
    assert again == []  # unchanged finding is not repeated


def test_cli_fails_cleanly_without_opt_in(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "n.toml"
    cfg.write_text("")
    assert main([str(cfg), "--state", str(tmp_path / "s.json")]) == 2
    assert "opt-in" in capsys.readouterr().err


# -- pace and the start of a problem ---------------------------------------------


def minutes(n: int) -> datetime:
    return T0 + timedelta(minutes=n)


def feed_at(steps: list[tuple[int, list[Measurement]]]) -> State:
    state = State()
    for minute, items in steps:
        stamped = [replace(m, time=minutes(minute)) for m in items]
        record_run(state, stamped, minutes(minute), CONFIG)
    return state


def test_a_bad_run_is_rechecked_soon_and_good_runs_keep_the_normal_rhythm() -> None:
    from habiwise.network_health import RECHECK, next_interval

    healthy = feed_at([(0, run_of(0))])
    assert next_interval(healthy, CONFIG) == timedelta(hours=6)
    glitch = feed_at([(0, run_of(0)), (360, down(0))])
    assert next_interval(glitch, CONFIG) == RECHECK
    assert is_due(glitch, minutes(360 + 3), CONFIG)  # within the grace of 5 minutes
    assert not is_due(glitch, minutes(360 + 2), CONFIG)


def test_a_fault_is_confirmed_in_minutes_and_recovery_noticed_in_minutes() -> None:
    state = State()
    heard: list[str] = []
    for minute, ok in ((0, True), (360, False), (365, False), (370, True)):
        items = run_of(0) if ok else down(0)
        stamped = [replace(m, time=minutes(minute)) for m in items]
        heard += [
            f"{d.kind}@{minute}"
            for d in record_run(state, stamped, minutes(minute), CONFIG)
        ]
    assert heard == ["opened@365", "recovered@370"]


def test_the_problem_is_dated_by_its_first_bad_measurement() -> None:
    state = feed_at([(0, run_of(0)), (360, down(0)), (365, down(0)), (370, down(0))])
    finding = state.findings["internet-unreachable"]
    assert finding.since == minutes(360)
    assert finding.first_seen == minutes(365)


def test_a_long_outage_relaxes_to_a_slower_check_and_history_is_capped() -> None:
    from habiwise.network_health import MAX_RUNS, RECHECK_SLOW, next_interval

    steps = [(360 + 5 * i, down(0)) for i in range(20)]  # 95 minutes of trouble
    state = feed_at([(0, run_of(0)), *steps])
    assert next_interval(state, CONFIG) == RECHECK_SLOW
    long_run = State()
    for i in range(MAX_RUNS + 50):
        record_run(
            long_run,
            [replace(m, time=minutes(i)) for m in run_of(0)],
            minutes(i),
            CONFIG,
        )
    assert len(long_run.runs) == MAX_RUNS


def test_a_scheduler_uses_the_pace_the_run_asked_for() -> None:
    from habiwise.runtime import Job, Scheduler

    now = [T0]
    asked = [timedelta(minutes=5)]
    job = Job("n", timedelta(hours=6), lambda: (0, ""), after_success=lambda: asked[0])
    scheduler = Scheduler([job], clock=lambda: now[0])
    scheduler.run_due()
    assert scheduler.states["n"].due - T0 == timedelta(minutes=5)
    asked[0] = timedelta(hours=6)
    now[0] = T0 + timedelta(minutes=5)
    scheduler.run_due()
    assert scheduler.states["n"].due - now[0] == timedelta(hours=6)
