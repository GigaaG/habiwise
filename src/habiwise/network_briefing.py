"""The network block of the Morning Studio snapshot and the phone's status line.

Built only from the local state file written by `network_check`; nothing is
measured here. The block carries codes, never sentences or addresses: the screens
word them. Thuis shows at most one card, and only when a real problem lasts or has
just been solved. A healthy network, an unknown one and an old one show nothing.
"""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final

from habiwise.network_health import (
    DEFAULT_INTERVAL_HOURS,
    Check,
    Finding,
    Outcome,
    Severity,
    State,
    load_state,
    summary,
)

STATE_NAME: Final = "network-state.json"
FRESH: Final = timedelta(hours=2 * DEFAULT_INTERVAL_HOURS + 1)
"""A run older than this no longer tells how the network is now."""
VALID: Final = timedelta(hours=48)
RECOVERED_SHOWN: Final = timedelta(hours=6)
"""How long Thuis mentions that a problem is solved."""

type Block = dict[str, Any]


def unavailable(reason: str) -> Block:
    return {"provenance": "unavailable", "reason": reason}


def _problems(state: State) -> list[Finding]:
    open_ = [
        f
        for f in state.findings.values()
        if f.recovered is None and f.severity is not Severity.INFO
    ]
    return sorted(
        open_, key=lambda f: (f.severity is not Severity.CRITICAL, f.first_seen)
    )


def _unknown_checks(state: State) -> list[str]:
    """Checks whose latest measurements could not run at all."""
    latest = state.runs[-1] if state.runs else []
    return [
        str(check)
        for check in Check
        if (items := [m for m in latest if m.check is check])
        and all(m.outcome is Outcome.UNKNOWN for m in items)
    ]


def build(state: State, now: datetime) -> Block:
    """Describe `state` at `now`. `provenance` is real, stale or unavailable."""
    last = state.last_run
    if last is None:
        return unavailable("not-run")
    age = now - last
    if age < timedelta(0):
        return unavailable("clock")
    if age > VALID:
        return unavailable("expired")
    status = "real" if age <= FRESH else "stale"
    block: Block = {
        "provenance": status,
        "checkedAt": last.isoformat(),
        "unknown": _unknown_checks(state),
        "problems": [],
        "card": None,
    }
    problems = _problems(state)
    block["problems"] = [f.key for f in problems]
    if status != "real":
        return block  # an old reading is never shown as the present
    numbers = summary(state.runs[-1])
    if problems:
        top = problems[0]
        block["card"] = {
            "kind": "problem",
            "key": top.key,
            "severity": str(top.severity),
            "since": top.first_seen.isoformat(),
            "more": len(problems) - 1,
            "latencyMs": numbers["latencyMs"],
            "failureRatio": numbers["failureRatio"],
        }
        return block
    solved = [
        f
        for f in state.findings.values()
        if f.recovered is not None
        and f.notified_severity is not None
        and now - f.recovered <= RECOVERED_SHOWN
    ]
    if solved:
        latest = max(solved, key=lambda f: f.recovered or now)
        block["card"] = {
            "kind": "solved",
            "key": latest.key,
            "since": (latest.recovered or now).isoformat(),
        }
    return block


def from_file(path: Path, now: datetime) -> Block:
    """The block for the state file at `path`; a missing or unusable file is unavailable."""
    try:
        return build(load_state(path), now)
    except ValueError:
        return unavailable("unreadable")
