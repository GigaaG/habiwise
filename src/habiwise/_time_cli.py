"""Command-line boundary for clock trust: assess, refuse before any write, report.

Every archive command passes through `run`. It assesses the clock before the
command starts, so a refusal happens before any archive write and before any
provider or broker contact, and it makes the run's guard the active one so the
archive can authorize each durable transaction again with fresh evidence.
"""

import argparse
import sys
from collections.abc import Callable
from datetime import UTC, datetime

from habiwise import time_integrity
from habiwise._cli import REFUSED, SafeArgumentParser
from habiwise._weather_cli import safe_label, utc_timestamp
from habiwise.observation_archive import FUTURE_MARGIN, ObservationArchive
from habiwise.time_integrity import (
    ClockRefused,
    DispatchRefused,
    Operation,
    TimeGuard,
    TimeState,
    behavior_matrix,
)

COMMANDS = ("time-status",)
# Read-only commands that report eligibility, freshness or coverage from the clock.
_CLOCK_DEPENDENT_READS = ("event-status", "refresh-status")
# Transactions that store the outcome of a provider request already made. Settling
# ones (fail_work, release_source) are authorized after a step, and run_cycle
# reports a refused finish_work itself, so only these can reach this message.
_IN_FLIGHT = ("finish_work", "finish_refresh")
_IMPORT_FLIGHT = ("import_chunk", "ingest", "import_source_artifact")

# One guard factory per process. Tests replace it with fake clocks and probes.
GuardFactory = Callable[[ObservationArchive, bool], TimeGuard]


def default_guard(archive: ObservationArchive, attested: bool) -> TimeGuard:
    wall = datetime.now(UTC)
    return TimeGuard(
        probe=time_integrity.kernel_synchronization,
        evidence=archive.time_evidence(wall, FUTURE_MARGIN),
        attested=attested,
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
        if not args.admit:
            return (Operation.PREVIEW,)
        return (Operation.REPAIR if args.repair_future_cursor else Operation.ADMIT,)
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
    assessment = guard.assess()
    now = time_integrity.now()
    evidence = archive.time_evidence(now, FUTURE_MARGIN)
    print(f"Clock  {assessment.summary()}")
    print(f"Synchronization evidence  {assessment.sync.value}")
    print(f"Operator attestation  {'given' if guard.attested else 'not given'}")
    shown = (
        ("Latest recorded time", evidence.high_water),
        ("Latest provider observation time", evidence.provider_time),
    )
    for label, value in shown:
        print(f"{label}  {utc_timestamp(value) if value else 'none'}")
    if evidence.high_water_from:
        print(f"Latest recorded time comes from  {evidence.high_water_from}")
    print(f"Time now  {utc_timestamp(now)}")
    print(
        f"Scopes with scan progress ahead of the clock  {len(evidence.future_scopes)}"
    )
    for scope in evidence.future_scopes:
        ahead = scope.cursor - now
        print(
            safe_label(
                f"  Held  {scope.station_id}  {scope.parameters}"
                f"  scanned through {utc_timestamp(scope.cursor)}"
                f"  ahead of the clock by {ahead.days} d {ahead.seconds // 3600} h"
                f"  unresolved range {'recorded' if scope.unresolved else 'none'}"
            )
        )
    if evidence.future_scopes:
        print(
            "  Coverage for these scopes is not established beyond the clock."
            " Recovery admission for them is held. See docs/time-integrity.md."
        )
    print("Operation  trusted  attested  unverified  anomalous")
    for row in behavior_matrix():
        cells = (row.trusted, row.attested, row.unverified, row.anomalous)
        print(
            f"{row.operation.value:<9}  "
            + "  ".join(f"{'allowed' if cell else 'refused':<9}" for cell in cells)
        )
    return 0


def _refused_during_run(refusal: ClockRefused) -> int:
    where = f" at {refusal.boundary}" if refusal.boundary else ""
    print(
        f"Time integrity: {refusal.operation.value} refused during the run{where}."
        f" Clock {refusal.assessment.summary()}.",
        file=sys.stderr,
    )
    print(
        "Work committed earlier in this run remains durable. The refused"
        " transaction made no change.",
        file=sys.stderr,
    )
    if isinstance(refusal, DispatchRefused):
        print(
            "The dispatch was refused before any transport work: this step made"
            " no provider request and opened no connection. A reservation that was"
            " committed earlier stays held until it expires; no request allowance"
            " was restored.",
            file=sys.stderr,
        )
    started = time_integrity.transports()
    if started:
        print(
            f"Provider requests and connections started in this run before the"
            f" refusal: {started}. Each one stays counted whatever became of its"
            " response.",
            file=sys.stderr,
        )
    if refusal.boundary in _IN_FLIGHT:
        print(
            "A provider request had already been made for this step. Its"
            " reservation is kept until it expires and its outcome was not"
            " recorded, so the work becomes eligible again later.",
            file=sys.stderr,
        )
    if refusal.boundary in _IMPORT_FLIGHT:
        print(
            "The response that was being stored was not recorded. Repeat the"
            " same scope in a new invocation once the clock is verified.",
            file=sys.stderr,
        )
    print(
        "Check time-status, then start a new invocation. A clock anomaly stays"
        " latched for the rest of an invocation.",
        file=sys.stderr,
    )
    return REFUSED


def run(
    args: argparse.Namespace,
    archive: ObservationArchive,
    command: Callable[[argparse.Namespace, ObservationArchive], int],
) -> int:
    """Assess the clock, refuse unsafe commands, then run with anchored time."""
    guard = _factory[0](archive, bool(getattr(args, "trust_clock", False)))
    needed = () if args.command in COMMANDS else operations(args)
    assessment = guard.assess()
    for operation in needed:
        if not assessment.permits(operation):
            print(assessment.startup_refusal(operation), file=sys.stderr)
            return REFUSED
    risky = any(
        operation not in (Operation.READ, Operation.PREVIEW) for operation in needed
    )
    uncertain = assessment.state is not TimeState.TRUSTED
    if needed and (uncertain and risky or assessment.state is TimeState.ANOMALOUS):
        print(f"Clock {assessment.summary()}.", file=sys.stderr)
    if "future-progress-warning" in assessment.reasons and risky:
        print(
            "Clock: a recovery scope holds scan progress ahead of the clock."
            " Admission for it is held. Run time-status.",
            file=sys.stderr,
        )
    if uncertain and (
        Operation.PREVIEW in needed or args.command in _CLOCK_DEPENDENT_READS
    ):
        print(
            f"Caution: the clock is {assessment.state.value}. Eligibility, freshness"
            " and coverage below are computed from it and may be wrong; nothing"
            " was reserved or consumed."
        )
    with time_integrity.active(guard):
        if args.command in COMMANDS:
            return _status(guard, archive)
        try:
            return command(args, archive)
        except ClockRefused as refusal:
            return _refused_during_run(refusal)
