"""Archive subcommands for KNMI gap recovery and one bounded collection session."""

import argparse
import math
import os
import random
import sys
import time
from collections.abc import Sequence
from datetime import datetime, timedelta

from habiwise import knmi_edr, knmi_refresh, time_integrity
from habiwise import knmi_notifications as notifications
from habiwise._cli import (
    REFUSED,
    SafeArgumentParser,
    bounded_whole_number,
    iso_timestamp,
)
from habiwise._event_cli import (
    ReceptionPrinter,
    _print_counts,
    _print_outcome,
    _print_stop,
    print_recovery_progress,
    print_request_accounting,
)
from habiwise._weather_cli import report_error, safe_label, utc_timestamp
from habiwise.collection_session import (
    SessionBudget,
    SessionBudgetError,
    acquire_within_budget,
    hold_remaining,
    receive_with_reconnect,
)
from habiwise.event_collection import ArchiveReceiver
from habiwise.knmi_notifications import MAX_MESSAGES
from habiwise.observation_archive import ObservationArchive
from habiwise.provider_refresh import RefreshScope
from habiwise.recovery import TRANSIENT, RecoveryPlan, ScopeRecovery
from habiwise.time_integrity import Operation

COMMANDS = ("recover-knmi", "collect-knmi")
_EVENTS = knmi_refresh.EVENT_POLICY
_GATE = knmi_refresh.POLICY
_RECOVERY = knmi_refresh.RECOVERY_POLICY
_RECONNECT = knmi_refresh.RECONNECT_POLICY
_MAX_SWEEP_HOURS = 24 * 7


def _utc_now() -> datetime:
    return time_integrity.now()


def _time(instant: datetime | None) -> str:
    return utc_timestamp(instant) if instant is not None else "none"


def _selection_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--station",
        action="append",
        required=True,
        help="exact KNMI EDR location ID (repeatable)",
    )
    parser.add_argument(
        "--parameters",
        required=True,
        help=f"comma-separated IDs from {', '.join(knmi_refresh.PARAMETERS)}",
    )
    parser.add_argument(
        "--since",
        type=iso_timestamp,
        help="declare collection coverage from this UTC time, at most the recovery horizon back",
    )


def add_commands(commands: "argparse._SubParsersAction[SafeArgumentParser]") -> None:
    recover = commands.add_parser(
        "recover-knmi",
        help="preview or explicitly admit local gap recovery work (never contacts KNMI)",
    )
    _selection_options(recover)
    recover.add_argument(
        "--admit", action="store_true", help="admit the planned recovery work"
    )
    recover.add_argument(
        "--sweep-hours",
        type=int,
        help=f"also reconcile completed ticks of the last 1–{_MAX_SWEEP_HOURS} hours",
    )
    recover.add_argument(
        "--clear-unresolved",
        action="store_true",
        help="with --admit: forget unresolved older ranges after a managed historical import",
    )
    recover.add_argument(
        "--repair-future-cursor",
        action="store_true",
        help="with --admit: move a scan cursor that lies ahead of the clock back to "
        "the start of its coverage, so skipped ticks are examined (observations "
        "are never changed; ranges older than the horizon stay unresolved)",
    )
    collect = commands.add_parser(
        "collect-knmi",
        help="preview or run one bounded collection session",
    )
    _selection_options(collect)
    collect.add_argument(
        "--live", action="store_true", help="authorize MQTT reception with reconnects"
    )
    collect.add_argument(
        "--execute", action="store_true", help="allow requests to KNMI EDR"
    )
    defaults = SessionBudget()
    collect.add_argument("--seconds", type=int, default=defaults.seconds)
    collect.add_argument(
        "--max-messages",
        type=bounded_whole_number(1, MAX_MESSAGES),
        default=defaults.messages,
        help=f"stop after 1–{MAX_MESSAGES} deliveries (default {defaults.messages})",
    )
    collect.add_argument("--max-connections", type=int, default=defaults.connections)
    collect.add_argument("--max-requests", type=int, default=defaults.requests)
    collect.add_argument("--idle-wait", type=int, default=defaults.idle_wait)
    collect.add_argument(
        "--ignore-hold",
        action="store_true",
        help="connect even though an earlier failure still holds connections",
    )


def run(args: argparse.Namespace, archive: ObservationArchive) -> int:
    if args.command == "recover-knmi":
        return _recover(args, archive)
    return _collect(args, archive)


def _planned_requests(scope: ScopeRecovery) -> int:
    per_request = _EVENTS.max_ticks
    return sum(
        math.ceil(((last - first) // _RECOVERY.step + 1) / per_request)
        for first, last in scope.missing_ranges
    )


def _print_scope(scope: ScopeRecovery) -> None:
    parameters = ",".join(scope.parameters)
    kind = "established now" if scope.established else "resumed"
    print(
        safe_label(
            f"Scope {scope.station_id}  {parameters}  {kind}"
            f"  coverage since {_time(scope.coverage_start)}"
            f"  examined {_time(scope.cursor_before)} to {_time(scope.cursor_after)}"
            f"  ticks {scope.examined}  missing {scope.missing}"
        )
    )
    for first, last in scope.missing_ranges:
        span = _time(first) if first == last else f"{_time(first)} to {_time(last)}"
        print(f"  Missing {span}")
    print(
        f"  New recovery work {scope.new}  Already pending {scope.already_pending}"
        f"  Incomplete {scope.incomplete}  Invalid {scope.invalid}"
        f"  Deferred {scope.deferred}  Revisited {scope.revisited}"
        f"  Reconciled {scope.reconciled}  Sweep remaining {scope.sweep_remaining}"
    )
    print(
        f"  Partial ticks {scope.partial_ticks}  Incomplete ticks {scope.incomplete_ticks}"
        f"  Invalid ticks {scope.invalid_ticks}  Revisit limit reached {scope.limited}"
        f"  Next revisit {_time(scope.next_revisit)}"
    )
    if scope.future_cursor is not None:
        print(
            f"  HELD  scanned through {_time(scope.future_cursor)}, ahead of the clock."
            " Ticks between the present and that cursor were never examined and a"
            " correct clock does not change that. Nothing was admitted for this scope."
            " Inspect with time-status. Explicit repair: recover-knmi --admit"
            " --repair-future-cursor."
        )
    if scope.restamped:
        print(
            f"  Repaired the scan pointer. Restamped {scope.restamped} pending"
            " recovery rows whose planning times lay ahead of the clock. No row,"
            " tick or observation was removed, and no provider evidence changed."
        )
    if scope.unresolved is not None:
        low, high = scope.unresolved
        print(
            f"  Unresolved older range {_time(low)} to {_time(high)}"
            "  outside automatic recovery. Use a managed historical import."
        )


def _print_plan(plan: RecoveryPlan, *, admitted: bool) -> None:
    verb = "admitted" if admitted else "would be admitted"
    for scope in plan.scopes:
        _print_scope(scope)
    requests = sum(_planned_requests(scope) for scope in plan.scopes)
    since = (
        f"  Reconciliation sweep from {_time(plan.sweep_since)}"
        if plan.sweep_since
        else ""
    )
    print(
        f"Recovery work {verb} {plan.total}  Deferred {plan.deferred}"
        f"  Admission room {plan.admission_room}  Pending before {plan.pending_before}"
        f"{since}"
    )
    print(
        f"Planned provider requests for missing ticks {requests}"
        f"  ({_EVENTS.max_ticks} ticks per request)  Next tick due {_time(plan.next_tick_due)}"
    )


def _selection(args: argparse.Namespace) -> tuple[RefreshScope, ...]:
    return knmi_refresh.scopes(
        args.station, tuple(part.strip() for part in args.parameters.split(","))
    )


def _print_policy(selection: Sequence[RefreshScope]) -> None:
    stations = ", ".join(scope.station.station_id for scope in selection)
    print(
        safe_label(
            f"KNMI stations {stations}  Parameters {','.join(selection[0].parameters)}"
        )
    )
    print(
        f"Recovery horizon {_RECOVERY.horizon.days} days"
        f"  Publication allowance {int(_RECOVERY.allowance.total_seconds() // 60)} min"
        f"  Per call {_RECOVERY.admit_limit} admissions"
        f"  Per scan window {_RECOVERY.scan_ticks} ticks per scope"
        f"  Pending headroom {_RECOVERY.pending_headroom}"
    )
    print(
        f"Revisit incomplete after {int(_RECOVERY.incomplete_cooldown.total_seconds() // 3600)} h,"
        f" partial after {int(_RECOVERY.partial_cooldown.total_seconds() // 3600)} h,"
        f" at most {_RECOVERY.max_revisits} times"
    )


def _sweep_start(args: argparse.Namespace, now: datetime) -> datetime | None:
    hours = args.sweep_hours
    if hours is None:
        return None
    if type(hours) is not int or not 1 <= hours <= _MAX_SWEEP_HOURS:
        raise ValueError(f"Choose a sweep from 1 to {_MAX_SWEEP_HOURS} hours.")
    return now - timedelta(hours=hours)


def _recover(args: argparse.Namespace, archive: ObservationArchive) -> int:
    now = _utc_now()
    selection = _selection(args)
    try:
        sweep = _sweep_start(args, now)
    except ValueError as error:
        report_error(error)
        return 2
    if args.clear_unresolved and not args.admit:
        print("Use --clear-unresolved together with --admit.", file=sys.stderr)
        return 2
    if args.repair_future_cursor and not args.admit:
        print("Use --repair-future-cursor together with --admit.", file=sys.stderr)
        return 2
    if args.repair_future_cursor and args.clear_unresolved:
        print(
            "Use --repair-future-cursor and --clear-unresolved in separate runs.",
            file=sys.stderr,
        )
        return 2
    _print_policy(selection)
    if not archive.path.exists():
        if args.admit:
            archive.initialize()
        else:
            print("Provider requests 0  MQTT connections 0")
            print(
                "No archive yet. Collection coverage starts at the first admitted scan."
            )
            return 0
    plan = archive.plan_recovery(
        selection,
        now,
        _RECOVERY,
        _EVENTS,
        session=notifications.SOURCE,
        since=args.since,
        sweep_from=sweep,
        admit=args.admit,
        clear_unresolved=args.clear_unresolved,
        repair_future_cursor=args.repair_future_cursor,
    )
    print("Provider requests 0  MQTT connections 0")
    _print_plan(plan, admitted=args.admit)
    if not args.admit:
        print("Preview only. Use --admit to admit recovery work.")
    print_recovery_progress(archive)
    _print_counts(archive, now)
    if args.admit and any(scope.future_cursor for scope in plan.scopes):
        print(
            "Held scopes were not admitted. See the HELD lines above.",
            file=sys.stderr,
        )
        return REFUSED
    return 0


def _collect(args: argparse.Namespace, archive: ObservationArchive) -> int:
    try:
        budget = SessionBudget(
            args.seconds,
            args.max_messages,
            args.max_connections,
            args.max_requests,
            args.idle_wait,
        )
    except SessionBudgetError as error:
        report_error(error)
        return 2
    selection = _selection(args)
    now = _utc_now()
    _print_policy(selection)
    print(
        f"Session limits  reception {budget.seconds} s  {budget.messages} deliveries"
        f"  {budget.connections} connections  {budget.requests} provider requests"
        f"  idle wait {budget.idle_wait} s"
    )
    print(
        f"Reconnect delay {int(_RECONNECT.initial.total_seconds())} s doubling to"
        f" {int(_RECONNECT.maximum.total_seconds())} s, jitter {int(_RECONNECT.jitter * 100)}%"
        "  Permanent failures never reconnect"
    )
    if not args.live and not args.execute:
        print("Preview only. Use --live for MQTT and --execute for EDR requests.")
        if not archive.path.exists():
            print("No archive yet.  Provider requests 0  MQTT connections 0")
            return 0
        plan = archive.plan_recovery(
            selection,
            now,
            _RECOVERY,
            _EVENTS,
            session=notifications.SOURCE,
            since=args.since,
            admit=False,
        )
        print("Provider requests 0  MQTT connections 0")
        _print_plan(plan, admitted=False)
        _print_counts(archive, now)
        return 0
    notification_key = os.environ.get(notifications.API_KEY_ENV, "")
    if args.execute:
        knmi_edr.configured_api_key()
    archive.initialize()
    failed = False
    rng = random.Random()
    if args.live:
        client_id, _ = archive.notification_session(notifications.SOURCE, now)
        summary = archive.collection_summary(notifications.SOURCE, now, _EVENTS)
        session = summary.session
        held = hold_remaining(session.hold_until if session else None, now)
        if held is not None and not args.ignore_hold:
            until = _time(now + held)
            print(
                f"Reception held until {until} after a {session.failure_kind if session else ''}"
                " connection failure. Use --ignore-hold to try anyway."
            )
        else:
            printer = ReceptionPrinter()
            receiver = ArchiveReceiver(
                archive,
                notifications.SOURCE,
                selection,
                _EVENTS,
                _utc_now,
                retain_backoff=True,
            )
            failed_at = session.failed_at if session else None

            def attempt(limits, emit):  # type: ignore[no-untyped-def]
                notifications.collect(
                    limits, client_id, notification_key, receiver, emit
                )

            def record_failure(kind: str, failures: int) -> None:
                nonlocal failed_at
                failed_at = _utc_now()
                archive.record_connection_failure(
                    notifications.SOURCE,
                    failed_at,
                    kind,
                    _RECONNECT.hold(kind, failures, rng),
                    failures=failures,
                )

            reception = receive_with_reconnect(
                attempt,
                budget,
                _RECONNECT,
                record_failure=record_failure,
                emit=printer,
                rng=rng,
                sleep=time.sleep,
                proceed=lambda: time_integrity.permits(Operation.RECEIVE),
                initial_failures=(
                    session.failures
                    if session and session.failure_kind == TRANSIENT
                    else 0
                ),
            )
            if reception.stabilized and failed_at is not None:
                archive.clear_connection_hold(notifications.SOURCE, failed_at)
            printer.summary()
            present = ", ".join("yes" if item else "no" for item in reception.resumed)
            print(
                f"Reception  connections {reception.attempts}"
                f"  broker session present {present or 'n/a'}"
                f"  failures {','.join(reception.failures) or 'none'}"
                f"  reconnect waits {', '.join(f'{wait:.1f} s' for wait in reception.waits) or 'none'}"
                f"  stopped {reception.stop}"
            )
            if reception.stop == "interrupted":
                print("Interrupted. Recovery planning and acquisition were skipped.")
                return 130
            failed = reception.failed
    if not time_integrity.permits(Operation.ADMIT):
        print(
            "The clock stopped being trustworthy during reception. Received "
            "notifications are durable. Admission and acquisition were skipped. "
            "Check time-status, then rerun.",
            file=sys.stderr,
        )
        return REFUSED
    plan = archive.plan_recovery(
        selection,
        _utc_now(),
        _RECOVERY,
        _EVENTS,
        session=notifications.SOURCE,
        since=args.since,
        admit=True,
    )
    _print_plan(plan, admitted=True)
    if args.execute:
        acquisition = acquire_within_budget(
            archive,
            _EVENTS,
            _GATE,
            knmi_refresh.variables,
            knmi_refresh.acquire_ticks,
            budget,
            clock=_utc_now,
            sleep=time.sleep,
            proceed=lambda: time_integrity.permits(Operation.ACQUIRE),
            may_prune=lambda: time_integrity.permits(Operation.PRUNE),
        )
        print(
            f"Provider requests {acquisition.requests}  waited {acquisition.waited:.0f} s"
        )
        print_request_accounting(
            sum(cycle.unrecorded for cycle in acquisition.cycles),
            sum(cycle.undispatched for cycle in acquisition.cycles),
        )
        for cycle in acquisition.cycles:
            for outcome in cycle.outcomes:
                _print_outcome(outcome)
                failed = failed or outcome.result != "stored"
        if acquisition.stopped is not None:
            _print_stop(acquisition.stopped)
    else:
        print("Provider requests 0  Acquisition skipped. Use --execute to acquire.")
    print_recovery_progress(archive)
    _print_counts(archive, _utc_now())
    if args.execute and acquisition.retention_refusal is not None:
        raise acquisition.retention_refusal  # see process-knmi: exit status 3
    if args.execute and (
        acquisition.stopped is not None
        and acquisition.stopped.decision == "clock-untrusted"
    ):
        return REFUSED
    return int(failed)
