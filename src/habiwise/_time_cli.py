"""Command-line boundary for clock trust: assess once, refuse before any write."""

import argparse
import sys
from collections.abc import Callable
from contextlib import nullcontext
from datetime import UTC, datetime

from habiwise import time_integrity
from habiwise._cli import SafeArgumentParser
from habiwise._weather_cli import utc_timestamp
from habiwise.knmi_edr import HISTORY_STEP
from habiwise.observation_archive import ObservationArchive
from habiwise.time_integrity import (
    Operation,
    TimeGuard,
    TimeState,
    behavior_matrix,
)

COMMANDS = ("time-status",)
REFUSED = 3  # exit status: the clock cannot be trusted for this operation

# One guard factory per process. Tests replace it with fake clocks and probes.
GuardFactory = Callable[[ObservationArchive, bool], TimeGuard]


def default_guard(archive: ObservationArchive, override: bool) -> TimeGuard:
    wall = datetime.now(UTC)
    evidence = archive.time_evidence(wall, HISTORY_STEP)
    return TimeGuard(
        probe=time_integrity.os_synchronization, evidence=evidence, override=override
    )


_factory: list[GuardFactory] = [default_guard]


def use_guard_factory(factory: GuardFactory) -> None:
    """Replace the guard factory (for tests and embedding)."""
    _factory[0] = factory


def add_commands(
    commands: "argparse._SubParsersAction[SafeArgumentParser]",
) -> None:
    commands.add_parser(
        "time-status",
        help="show clock trust, its evidence and what each state permits (offline)",
    )


def operations(args: argparse.Namespace) -> tuple[Operation, ...]:
    """The time-dependent operations a command performs, from its own options."""
    command = args.command
    execute = bool(getattr(args, "execute", False))
    if command == "receive-knmi":
        return (Operation.RECEIVE,) if args.live else (Operation.PREVIEW,)
    if command == "recover-knmi":
        return (Operation.ADMIT,) if args.admit else (Operation.PREVIEW,)
    if command == "collect-knmi":
        if not (args.live or execute):
            return (Operation.PREVIEW,)
        # Reception, the planning that follows it and optionally acquisition.
        live = (Operation.RECEIVE,) if args.live else ()
        return (*live, Operation.ADMIT, *((Operation.ACQUIRE,) if execute else ()))
    if command == "process-knmi":
        return (Operation.ACQUIRE,) if execute else (Operation.PREVIEW,)
    if command in ("refresh-knmi", "import-knmi", "import-wow"):
        return (Operation.ACQUIRE,) if execute else (Operation.PREVIEW,)
    if command in ("ingest-knmi", "ingest-wow"):
        return (Operation.ACQUIRE,)
    return (Operation.READ,)


def _status(guard: TimeGuard, archive: ObservationArchive) -> int:
    assessment = guard.assessment
    now = time_integrity.now()
    evidence = archive.time_evidence(now, HISTORY_STEP)
    print(f"Clock  {assessment.summary()}")
    print(f"Synchronization evidence  {assessment.sync.value}")
    shown = (
        ("Latest recorded time", evidence.high_water),
        ("Latest provider observation time", evidence.provider_time),
    )
    for label, value in shown:
        print(f"{label}  {utc_timestamp(value) if value else 'none'}")
    print(
        "Scan progress ahead of the clock  "
        + ("yes" if evidence.future_progress else "no")
    )
    print(f"Time now  {utc_timestamp(now)}")
    print("Operation  trusted  unverified  unsynchronized  anomalous")
    for row in behavior_matrix():
        cells = (row.trusted, row.unverified, row.unsynchronized, row.anomalous)
        print(
            f"{row.operation.value:<9}  "
            + "  ".join(f"{'allowed' if cell else 'refused':<11}" for cell in cells)
        )
    return 0


def run(
    args: argparse.Namespace,
    archive: ObservationArchive,
    command: Callable[[argparse.Namespace, ObservationArchive], int],
) -> int:
    """Assess the clock, refuse unsafe commands, then run with anchored time."""
    guard = _factory[0](archive, bool(getattr(args, "trust_clock", False)))
    needed = () if args.command in COMMANDS else operations(args)
    assessment = guard.assessment
    for operation in needed:
        if not assessment.permits(operation):
            print(assessment.refusal(operation), file=sys.stderr)
            return REFUSED
    risky = any(
        operation not in (Operation.READ, Operation.PREVIEW) for operation in needed
    )
    warn = (
        assessment.state is TimeState.ANOMALOUS
        or (risky and assessment.state is not TimeState.TRUSTED)
        or "future-progress-warning" in assessment.reasons
    )
    if needed and warn:
        print(f"Clock {assessment.summary()}.", file=sys.stderr)
    with (
        time_integrity.active(guard)
        if needed or args.command in COMMANDS
        else nullcontext()
    ):
        if args.command in COMMANDS:
            return _status(guard, archive)
        return command(args, archive)
