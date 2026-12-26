"""Provider-neutral home network health: measurements, findings and local history.

Probes (see `network_probe`) produce `Measurement` values. This module judges
them, keeps a small local history and turns changes into findings that carry
evidence, severity and confidence. Nothing here knows a modem or router brand.

Rules that hold throughout:
- A check that failed to run is `unknown`, never healthy.
- Findings are deduplicated by key. A notification is due only when a finding
  opens or recovers, never for an unchanged finding.
- Evidence and stored text never contain IP addresses, MAC addresses or
  registered secrets; `redact` removes them before anything is persisted.
"""

import json
import os
import re
import statistics
import tempfile
import tomllib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Final, Protocol

from habiwise import _credentials

STATE_VERSION: Final = 1
HISTORY_DAYS: Final = 14
ALLOWED_INTERVAL_HOURS: Final = (3, 6)
DEFAULT_INTERVAL_HOURS: Final = 6
MAX_TARGETS: Final = 5
_IPV4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
_IPV6 = re.compile(r"\b(?:[0-9a-f]{1,4}:){2,7}[0-9a-f]{1,4}\b", re.IGNORECASE)
_MAC = re.compile(r"\b[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}\b", re.IGNORECASE)
_NAME = re.compile(r"[a-z0-9][a-z0-9.-]{0,252}", re.IGNORECASE)


class Check(StrEnum):
    REACHABILITY = "reachability"
    LATENCY = "latency"
    CONNECT_FAILURES = "connect_failures"
    DNS = "dns"


class Outcome(StrEnum):
    OK = "ok"
    FAILED = "failed"
    UNKNOWN = "unknown"  # the check could not run; says nothing about health


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class Confidence(StrEnum):
    CONFIRMED = "confirmed"
    LIKELY = "likely"
    SUSPECTED = "suspected"


@dataclass(frozen=True)
class Measurement:
    """One observation. `value` is milliseconds for latency, a 0..1 ratio for failures."""

    check: Check
    outcome: Outcome
    time: datetime
    source: str
    value: float | None = None
    detail: str = ""


@dataclass(frozen=True)
class Thresholds:
    latency_ms: float = 100.0
    failure_ratio: float = 0.2
    consecutive_runs: int = 2
    """A problem must persist this many runs before it becomes a finding."""
    trend_factor: float = 1.5
    """Latency above this multiple of the earlier baseline is a trend finding."""


@dataclass(frozen=True)
class NetworkConfig:
    interval_hours: int = DEFAULT_INTERVAL_HOURS
    targets: tuple[str, ...] = ("one.one.one.one", "dns.google")
    dns_names: tuple[str, ...] = ("example.com",)
    samples: int = 5
    timeout_seconds: float = 3.0
    thresholds: Thresholds = field(default_factory=Thresholds)


@dataclass(frozen=True)
class Finding:
    key: str
    severity: Severity
    confidence: Confidence
    title: str
    action: str
    evidence: tuple[str, ...]
    first_seen: datetime
    since: datetime
    """When the first bad measurement of this problem was taken (`first_seen` is when it was recognised)."""
    last_seen: datetime
    recovered: datetime | None = None
    notified_severity: Severity | None = None
    notified_recovery: bool = False


class Probe(Protocol):
    """Takes the measurements of one run. Must never raise for an unreachable network."""

    def measure(self, config: NetworkConfig, now: datetime) -> list[Measurement]: ...


def redact(text: str) -> str:
    """Remove addresses and registered secrets from text that may be stored or shown."""
    for secret in _credentials.configured_secrets():
        text = text.replace(secret, _credentials.REDACTED)
    for pattern in (_MAC, _IPV4, _IPV6):
        text = pattern.sub("[address]", text)
    return text


def _name_list(
    table: Mapping[str, object], key: str, default: tuple[str, ...]
) -> tuple[str, ...]:
    value = table.get(key, list(default))
    if (
        not isinstance(value, list)
        or not 1 <= len(value) <= MAX_TARGETS
        or not all(isinstance(v, str) and _NAME.fullmatch(v) for v in value)
    ):
        raise ValueError(f"Network: {key} must list 1 to {MAX_TARGETS} host names.")
    if any(_IPV4.fullmatch(v) for v in value):
        raise ValueError(f"Network: {key} takes host names, not IP addresses.")
    return tuple(value)


def _bounded(
    table: Mapping[str, object], key: str, default: float, low: float, high: float
) -> float:
    value = table.get(key, default)
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not low <= value <= high
    ):
        raise ValueError(f"Network: {key} must be a number from {low:g} to {high:g}.")
    return float(value)


def load_config(path: Path) -> NetworkConfig:
    """Read the optional [network] table. Network checks run only when it exists."""
    with path.open("rb") as handle:
        table = tomllib.load(handle).get("network")
    if not isinstance(table, dict):
        raise ValueError(
            "Network checks are opt-in: add a [network] table to enable them."
        )
    interval = int(_bounded(table, "interval_hours", DEFAULT_INTERVAL_HOURS, 1, 24))
    if interval not in ALLOWED_INTERVAL_HOURS:
        raise ValueError("Network: interval_hours must be 3 or 6.")
    defaults = Thresholds()
    return NetworkConfig(
        interval_hours=interval,
        targets=_name_list(table, "targets", NetworkConfig().targets),
        dns_names=_name_list(table, "dns_names", NetworkConfig().dns_names),
        samples=int(_bounded(table, "samples", 5, 3, 10)),
        timeout_seconds=_bounded(table, "timeout_seconds", 3.0, 0.5, 10),
        thresholds=Thresholds(
            latency_ms=_bounded(table, "latency_ms", defaults.latency_ms, 10, 2000),
            failure_ratio=_bounded(
                table, "failure_ratio", defaults.failure_ratio, 0.05, 1
            ),
            consecutive_runs=int(
                _bounded(table, "consecutive_runs", defaults.consecutive_runs, 1, 6)
            ),
            trend_factor=_bounded(table, "trend_factor", defaults.trend_factor, 1.2, 5),
        ),
    )


# --- State ---------------------------------------------------------------------------


@dataclass
class State:
    runs: list[list[Measurement]] = field(default_factory=list)
    findings: dict[str, Finding] = field(default_factory=dict)

    @property
    def last_run(self) -> datetime | None:
        return self.runs[-1][0].time if self.runs and self.runs[-1] else None


RECHECK: Final = timedelta(minutes=5)
RECHECK_SLOW: Final = timedelta(minutes=30)
RECHECK_SLOW_AFTER: Final = timedelta(hours=1)
MAX_RUNS: Final = 400
"""History cap, so a long outage measured every few minutes cannot grow the file."""
SCHEDULE_GRACE: Final = timedelta(minutes=2)
"""A scheduler that fires a moment early must not skip a whole interval."""


def _needs_recheck(run: list[Measurement], thresholds: Thresholds) -> bool:
    latency = _latency(run)
    ratio = _failure_ratio(run)
    return (
        any(m.outcome is Outcome.FAILED for m in run)
        or (ratio is not None and ratio >= thresholds.failure_ratio)
        or (latency is not None and latency > thresholds.latency_ms)
    )


def next_interval(state: State, config: NetworkConfig) -> timedelta:
    """Time to the next run: the configured interval when all is well, a short one while
    something looks wrong, so a fault is confirmed and a recovery noticed within minutes.

    After an hour of trouble the rhythm relaxes to half an hour, so a long outage does
    not mean hundreds of measurements a day. Nothing wrong at all keeps the interval.
    """
    normal = timedelta(hours=config.interval_hours)
    if not state.runs or not state.runs[-1]:
        return normal
    open_ = [
        f
        for f in state.findings.values()
        if f.recovered is None and f.severity is not Severity.INFO
    ]
    if not open_ and not _needs_recheck(state.runs[-1], config.thresholds):
        return normal
    last = state.runs[-1][0].time
    trouble_since = min((f.since for f in open_), default=last)
    return RECHECK_SLOW if last - trouble_since > RECHECK_SLOW_AFTER else RECHECK


def is_due(state: State, now: datetime, config: NetworkConfig) -> bool:
    last = state.last_run
    return (
        last is None
        or now - last >= next_interval(state, config) - SCHEDULE_GRACE
        or now < last
    )


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _when(value: object) -> datetime | None:
    return datetime.fromisoformat(value) if isinstance(value, str) else None


def save_state(state: State, path: Path) -> None:
    payload = {
        "version": STATE_VERSION,
        "runs": [
            [
                {
                    "check": m.check,
                    "outcome": m.outcome,
                    "time": m.time.isoformat(),
                    "source": m.source,
                    "value": m.value,
                    "detail": redact(m.detail),
                }
                for m in run
            ]
            for run in state.runs
        ],
        "findings": [
            {
                "key": f.key,
                "severity": f.severity,
                "confidence": f.confidence,
                "title": f.title,
                "action": f.action,
                "evidence": [redact(e) for e in f.evidence],
                "first_seen": f.first_seen.isoformat(),
                "since": f.since.isoformat(),
                "last_seen": f.last_seen.isoformat(),
                "recovered": _iso(f.recovered),
                "notified_severity": f.notified_severity,
                "notified_recovery": f.notified_recovery,
            }
            for f in state.findings.values()
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(payload, out, indent=1)
        os.replace(name, path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


def load_state(path: Path) -> State:
    """Read the state file. A missing file is a fresh state; an unreadable or
    incompatible one raises and is left untouched."""
    if not path.exists():
        return State()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw["version"] != STATE_VERSION:
            raise ValueError(f"unsupported state version {raw['version']!r}")
        runs = [
            [
                Measurement(
                    Check(m["check"]),
                    Outcome(m["outcome"]),
                    datetime.fromisoformat(m["time"]),
                    m["source"],
                    m["value"],
                    m["detail"],
                )
                for m in run
            ]
            for run in raw["runs"]
        ]
        findings = {
            f["key"]: Finding(
                f["key"],
                Severity(f["severity"]),
                Confidence(f["confidence"]),
                f["title"],
                f["action"],
                tuple(f["evidence"]),
                datetime.fromisoformat(f["first_seen"]),
                datetime.fromisoformat(f["since"]),
                datetime.fromisoformat(f["last_seen"]),
                _when(f["recovered"]),
                Severity(f["notified_severity"]) if f["notified_severity"] else None,
                bool(f["notified_recovery"]),
            )
            for f in raw["findings"]
        }
    except (KeyError, ValueError, TypeError, json.JSONDecodeError) as error:
        raise ValueError(
            f"Network state at {path.name} is not usable ({error}); it was left unchanged."
        ) from error
    return State(runs, findings)


# --- Evaluation ----------------------------------------------------------------------


def _by_check(run: Iterable[Measurement], check: Check) -> list[Measurement]:
    return [m for m in run if m.check is check]


def _reachable(run: list[Measurement]) -> bool | None:
    """True/False when known, None when no reachability measurement ran."""
    known = [
        m
        for m in _by_check(run, Check.REACHABILITY)
        if m.outcome is not Outcome.UNKNOWN
    ]
    return any(m.outcome is Outcome.OK for m in known) if known else None


def _latency(run: list[Measurement]) -> float | None:
    values = [
        m.value
        for m in _by_check(run, Check.LATENCY)
        if m.outcome is Outcome.OK and m.value is not None
    ]
    return statistics.median(values) if values else None


def _failure_ratio(run: list[Measurement]) -> float | None:
    values = [
        m.value
        for m in _by_check(run, Check.CONNECT_FAILURES)
        if m.outcome is not Outcome.UNKNOWN and m.value is not None
    ]
    return max(values) if values else None


def _dns_failed(run: list[Measurement]) -> bool | None:
    known = [m for m in _by_check(run, Check.DNS) if m.outcome is not Outcome.UNKNOWN]
    return all(m.outcome is Outcome.FAILED for m in known) if known else None


def _persisting(flags: list[bool | None], count: int) -> bool:
    return len(flags) >= count and all(flag is True for flag in flags[-count:])


def summary(run: list[Measurement]) -> dict[str, float | None]:
    """The two numbers a screen may quote from a run; None when it has no such value."""
    return {"latencyMs": _latency(run), "failureRatio": _failure_ratio(run)}


type Problem = tuple[Severity, Confidence, str, str, tuple[str, ...], datetime]


def _since(
    runs: list[list[Measurement]], bad: Callable[[list[Measurement]], bool | None]
) -> datetime:
    """Time of the first bad run in the unbroken streak that ends with the latest run.

    A run that could not judge (None) neither breaks nor extends the streak.
    """
    first = runs[-1][0].time
    for run in reversed(runs):
        verdict = bad(run)
        if verdict is False:
            break
        if verdict is True and run:
            first = run[0].time
    return first


def evaluate(
    runs: list[list[Measurement]], thresholds: Thresholds
) -> dict[str, Problem]:
    """Judge the history. Returns the problems that exist now, keyed for deduplication.

    Needs `consecutive_runs` bad runs in a row, so one glitch is not a finding, and
    an unknown run neither confirms nor clears a problem.
    """
    if not runs:
        return {}
    n = thresholds.consecutive_runs
    latest = runs[-1]
    time = latest[0].time.isoformat(timespec="minutes") if latest else "unknown time"
    found: dict[str, Problem] = {}

    offline = [None if (r := _reachable(run)) is None else not r for run in runs[-n:]]
    if _persisting(offline, n):
        found["internet-unreachable"] = (
            Severity.CRITICAL,
            Confidence.LIKELY,
            "Internet not reachable from this device",
            "Check the modem, cable and power. If the modem shows no fault, "
            "contact the provider.",
            (f"Every reachability check failed in the last {n} runs, up to {time}.",),
            _since(runs, lambda r: None if (x := _reachable(r)) is None else not x),
        )
    reachable = _reachable(latest)

    dns = [_dns_failed(run) if _reachable(run) else None for run in runs[-n:]]
    if _persisting(dns, n) and reachable:
        found["dns-failing"] = (
            Severity.WARNING,
            Confidence.CONFIRMED,
            "Name lookups fail while the internet is reachable",
            "Try restarting the router, or choose another DNS server on the router or modem.",
            (
                f"DNS lookups failed in the last {n} runs while hosts stayed reachable, up to {time}.",
            ),
            _since(runs, lambda r: _dns_failed(r) if _reachable(r) else None),
        )

    slow = [
        None if (v := _latency(run)) is None else v > thresholds.latency_ms
        for run in runs[-n:]
    ]
    if _persisting(slow, n):
        value = _latency(latest) or 0.0
        found["latency-high"] = (
            Severity.WARNING,
            Confidence.CONFIRMED,
            "Connections are slow to start",
            "Check for heavy use, Wi-Fi congestion or distance to the access point.",
            (
                f"Median connect time {value:.0f} ms, above {thresholds.latency_ms:.0f} ms in the last {n} runs, up to {time}.",
            ),
            _since(
                runs,
                lambda r: (
                    None if (v := _latency(r)) is None else v > thresholds.latency_ms
                ),
            ),
        )
    elif len(runs) >= 6:
        recent = [v for run in runs[-3:] if (v := _latency(run)) is not None]
        earlier = [v for run in runs[:-3] if (v := _latency(run)) is not None]
        if len(recent) == 3 and len(earlier) >= 3:
            base = statistics.median(earlier)
            now = statistics.median(recent)
            if base > 0 and now > base * thresholds.trend_factor:
                found["latency-trend"] = (
                    Severity.INFO,
                    Confidence.LIKELY,
                    "Connections are getting slower",
                    "Not urgent. Watch whether it continues; note recent changes to the network.",
                    (
                        f"Median connect time {now:.0f} ms over the last 3 runs against {base:.0f} ms before, up to {time}.",
                    ),
                    runs[-3][0].time,
                )

    lossy = [
        None if (v := _failure_ratio(run)) is None else v >= thresholds.failure_ratio
        for run in runs[-n:]
    ]
    if _persisting(lossy, n) and reachable:
        ratio = _failure_ratio(latest) or 0.0
        found["connections-unstable"] = (
            Severity.WARNING,
            Confidence.CONFIRMED,
            "Many connection attempts fail",
            "Check Wi-Fi signal and cabling. A wired test shows whether Wi-Fi is the cause.",
            (
                f"{ratio:.0%} of connection attempts failed in the last {n} runs, up to {time}. "
                "This counts TCP connections, not ICMP packet loss.",
            ),
            _since(
                runs,
                lambda r: (
                    None
                    if (v := _failure_ratio(r)) is None
                    else v >= thresholds.failure_ratio
                ),
            ),
        )
    return found


def update_findings(state: State, now: datetime, thresholds: Thresholds) -> None:
    """Open, refresh or recover findings from the history."""
    current = evaluate(state.runs, thresholds)
    for key, (severity, confidence, title, action, evidence, since) in current.items():
        old = state.findings.get(key)
        keep = old is not None and old.recovered is None
        state.findings[key] = Finding(
            key,
            severity,
            confidence,
            title,
            action,
            tuple(redact(e) for e in evidence),
            first_seen=old.first_seen if old and keep else now,
            since=min(old.since, since) if old and keep else since,
            last_seen=now,
            notified_severity=old.notified_severity if old and keep else None,
        )
    # Recover only on a clean, known run; an unknown run leaves the finding open.
    latest = state.runs[-1] if state.runs else []
    solved_at = latest[0].time if latest else now
    for key, old in list(state.findings.items()):
        if key in current or old.recovered is not None:
            continue
        if _can_judge(key, latest):
            state.findings[key] = replace(old, recovered=solved_at)


_CHECK_FOR = {
    "internet-unreachable": Check.REACHABILITY,
    "dns-failing": Check.DNS,
    "latency-high": Check.LATENCY,
    "latency-trend": Check.LATENCY,
    "connections-unstable": Check.CONNECT_FAILURES,
}


def _can_judge(key: str, run: list[Measurement]) -> bool:
    check = _CHECK_FOR.get(key)
    return check is not None and any(
        m.outcome is not Outcome.UNKNOWN for m in _by_check(run, check)
    )


@dataclass(frozen=True)
class Notification:
    finding: Finding
    kind: str  # "opened" or "recovered"


def due_notifications(state: State) -> list[Notification]:
    """Return what the user should hear now and mark it delivered.

    INFO findings are kept for review but never notify. A finding that was never
    notified before recovering is not announced either.
    """
    due: list[Notification] = []
    for key, f in list(state.findings.items()):
        if f.recovered is not None:
            if f.notified_severity is not None and not f.notified_recovery:
                due.append(Notification(f, "recovered"))
                state.findings[key] = replace(f, notified_recovery=True)
            continue
        if f.severity is Severity.INFO:
            continue
        if f.notified_severity is not None:
            continue
        due.append(Notification(f, "opened"))
        state.findings[key] = replace(f, notified_severity=f.severity)
    return due


def record_run(
    state: State, measurements: list[Measurement], now: datetime, config: NetworkConfig
) -> list[Notification]:
    """Add one run, update findings, prune old history and return due notifications."""
    state.runs.append(measurements)
    cutoff = now - timedelta(days=HISTORY_DAYS)
    state.runs[:] = [r for r in state.runs if r and r[0].time >= cutoff][-MAX_RUNS:]
    update_findings(state, now, config.thresholds)
    state.findings = {
        k: f
        for k, f in state.findings.items()
        if f.recovered is None or f.recovered >= cutoff
    }
    return due_notifications(state)
