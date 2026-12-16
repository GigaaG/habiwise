"""Archive subcommands for durable KNMI notification receipt and event work."""

import argparse
import os
import sys
import time
from datetime import datetime

from habiwise import knmi_edr, knmi_refresh, time_integrity
from habiwise import knmi_notifications as notifications
from habiwise._cli import REFUSED, SafeArgumentParser, bounded_whole_number, group_id
from habiwise._weather_cli import report_error, safe_label, utc_timestamp
from habiwise.event_collection import (
    PRIORITIES,
    ArchiveReceiver,
    ClaimResult,
    WorkGroup,
    WorkItem,
    WorkOutcome,
    plan_groups,
    run_cycle,
    select_group,
)
from habiwise.observation_archive import ObservationArchive
from habiwise.time_integrity import Operation

COMMANDS = ("receive-knmi", "process-knmi", "event-status")
_POLICY = knmi_refresh.EVENT_POLICY
_GATE = knmi_refresh.POLICY
_MAX_BUDGET = 10
_STATUS_LIMIT = 20
_MAX_STATUS_LIMIT = 200


def _utc_now() -> datetime:
    return time_integrity.now()


def _time(instant: datetime | None) -> str:
    return utc_timestamp(instant) if instant is not None else "none"


def add_commands(commands: "argparse._SubParsersAction[SafeArgumentParser]") -> None:
    receive = commands.add_parser(
        "receive-knmi",
        help="preview or explicitly receive KNMI file events into the archive",
    )
    receive.add_argument(
        "--station",
        action="append",
        required=True,
        help="exact KNMI EDR location ID (repeatable)",
    )
    receive.add_argument(
        "--parameters",
        required=True,
        help=f"comma-separated IDs from {', '.join(knmi_refresh.PARAMETERS)}",
    )
    receive.add_argument(
        "--live", action="store_true", help="authorize one MQTT connection"
    )
    receive.add_argument(
        "--seconds", type=int, default=1800, help="session duration, 1–1800 seconds"
    )
    receive.add_argument(
        "--max-messages",
        type=bounded_whole_number(1, notifications.MAX_MESSAGES),
        default=3,
        help=f"stop after 1–{notifications.MAX_MESSAGES} deliveries",
    )
    process = commands.add_parser(
        "process-knmi", help="preview or explicitly run one bounded event work cycle"
    )
    process.add_argument(
        "--execute", action="store_true", help="allow eligible requests to KNMI EDR"
    )
    process.add_argument(
        "--max-requests",
        type=int,
        default=_POLICY.request_budget,
        help=f"request budget (default {_POLICY.request_budget}, maximum {_MAX_BUDGET})",
    )
    process.add_argument(
        "--expect-group",
        type=group_id,
        help="with --execute and one request: run only if the preview's group is still next",
    )
    status = commands.add_parser(
        "event-status", help="inspect durable KNMI events and work offline"
    )
    status.add_argument(
        "--limit",
        type=int,
        default=_STATUS_LIMIT,
        help=f"work rows to list (default {_STATUS_LIMIT}, maximum {_MAX_STATUS_LIMIT})",
    )


def run(args: argparse.Namespace, archive: ObservationArchive) -> int:
    if args.command == "receive-knmi":
        return _receive(args, archive)
    if args.command == "process-knmi":
        return _process(args, archive)
    return _status(args, archive)


def _receive(args: argparse.Namespace, archive: ObservationArchive) -> int:
    try:
        limits = notifications.SessionLimits(args.seconds, args.max_messages)
    except notifications.NotificationError as error:
        report_error(error)
        return 2
    selection = knmi_refresh.scopes(
        args.station, tuple(part.strip() for part in args.parameters.split(","))
    )
    stations = ", ".join(scope.station.station_id for scope in selection)
    print(
        safe_label(
            f"KNMI stations {stations}  Parameters {','.join(selection[0].parameters)}"
        )
    )
    print(
        f"Endpoint wss://{notifications.HOST}:{notifications.PORT}"
        f"{notifications.WEBSOCKET_PATH}  MQTT 5  QoS 1"
    )
    for topic in notifications.TOPICS:
        print(f"Topic {topic}")
    print(
        f"Session clean start off  expiry {notifications.SESSION_EXPIRY_SECONDS} s"
        "  acknowledgement after archive commit"
    )
    print(
        f"Limits {limits.seconds} s  {limits.messages} deliveries  "
        f"Coalescing {int(_POLICY.coalesce.total_seconds())} s"
    )
    if not args.live:
        known = "unknown"
        if archive.path.exists():
            summary = archive.collection_summary(
                notifications.SOURCE, _utc_now(), _POLICY
            )
            known = "stored" if summary.session is not None else "not yet created"
        print(f"Production client ID {known}  Provider requests 0  MQTT connections 0")
        print("Preview only. Use --live to receive notifications into the archive.")
        return 0
    key = os.environ.get(notifications.API_KEY_ENV, "")
    archive.initialize()
    client_id, _ = archive.notification_session(notifications.SOURCE, _utc_now())
    printer = ReceptionPrinter()
    try:
        # The session record above is a separate, earlier transaction: decide
        # again immediately before connecting.
        time_integrity.check_dispatch(Operation.RECEIVE, "receive_dispatch")
        notifications.collect(
            limits,
            client_id,
            key,
            ArchiveReceiver(
                archive, notifications.SOURCE, selection, _POLICY, _utc_now
            ),
            printer,
        )
    except time_integrity.DispatchRefused:
        print(
            "Time integrity: the MQTT connection was refused after the session was"
            " recorded. No connection was attempted. Check time-status, then rerun.",
            file=sys.stderr,
        )
        return REFUSED
    finally:
        printer.summary()
    return 0


class ReceptionPrinter:
    """Print reception records as they arrive and count them for a closing summary."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    def __call__(self, record: dict[str, object]) -> None:
        counts = self.counts
        status = str(record["status"])
        counts[status] = counts.get(status, 0) + 1
        if status in ("new", "duplicate", "conflict", "rejected"):
            delivery = "qos0" if record["qos"] == 0 else "acknowledged"
            counts[delivery] = counts.get(delivery, 0) + 1
        for name in ("new_work", "merged_work", "reactivated_work"):
            value = record.get(name, 0)
            counts[name] = counts.get(name, 0) + (
                value if isinstance(value, int) else 0
            )
        if status == "connected":
            present = "yes" if record["session_present"] else "no"
            print(f"Connected  broker session present {present}", flush=True)
        elif status == "resumed":
            print("Resumed the existing subscription.", flush=True)
        elif status == "subscribed":
            granted = record["granted_qos"]
            assert isinstance(granted, dict)
            qos = ", ".join(
                f"{topic.rsplit('/', 1)[1]} {code}" for topic, code in granted.items()
            )
            durable = (
                "yes"
                if record["durable"]
                else "no (QoS 0 deliveries are not redelivered)"
            )
            print(f"Subscribed  granted QoS {qos}  durable {durable}", flush=True)
        elif status in ("new", "duplicate", "conflict"):
            invalid = record.get("invalid_work", 0)
            skipped = f"  invalid work {invalid}" if invalid else ""
            print(
                f"Notification {status}  {record['event_type']}  valid {_iso(record['valid_at'])}"
                f"  new work {record['new_work']}  merged {record['merged_work']}"
                f"  reactivated {record['reactivated_work']}{skipped}",
                flush=True,
            )
        elif status == "rejected":
            print(f"Rejected delivery  {record['reason']}", flush=True)
        elif status == "failed":
            print(
                safe_label(f"Connection failed ({record['kind']})  {record['reason']}"),
                flush=True,
            )
        else:
            reason = status.replace("_", " ")
            print(
                f"Stopped  {reason}  deliveries {record.get('received', 0)}", flush=True
            )

    def summary(self) -> None:
        counts = self.counts
        received = sum(
            counts.get(name, 0) for name in ("new", "duplicate", "conflict", "rejected")
        )
        print(
            f"Received {received}  New events {counts.get('new', 0)}"
            f"  Duplicates {counts.get('duplicate', 0)}  Conflicts {counts.get('conflict', 0)}"
            f"  Rejected {counts.get('rejected', 0)}"
        )
        print(
            f"New work {counts.get('new_work', 0)}  Merged work {counts.get('merged_work', 0)}"
            f"  Reactivated work {counts.get('reactivated_work', 0)}"
            f"  Acknowledged {counts.get('acknowledged', 0)}  Provider requests 0"
            f"  QoS 0 deliveries {counts.get('qos0', 0)}"
        )


def _iso(value: object) -> str:
    return utc_timestamp(datetime.fromisoformat(str(value)))


def _group_line(group: WorkGroup, prefix: str) -> str:
    ticks = len(group.items)
    span = (
        _time(group.first)
        if ticks == 1
        else f"{_time(group.first)} to {_time(group.last)}"
    )
    return safe_label(
        f"{prefix}  {group.station_id}  {','.join(group.parameters)}  {span}"
        f"  ticks {ticks}  priority {PRIORITIES[group.priority]}"
        f"  waiting since {_time(group.waiting_since)}"
        f"  origin {group.origin}  group {group.fingerprint}"
    )


def _process(args: argparse.Namespace, archive: ObservationArchive) -> int:
    budget = args.max_requests
    if type(budget) is not int or not 1 <= budget <= _MAX_BUDGET:
        print(f"Choose a request budget from 1 to {_MAX_BUDGET}.", file=sys.stderr)
        return 2
    expected = args.expect_group
    if expected is not None and (not args.execute or budget != 1):
        print(
            "Use --expect-group together with --execute and --max-requests 1.",
            file=sys.stderr,
        )
        return 2
    if not args.execute:
        return _preview(archive, budget)
    knmi_edr.configured_api_key()
    result = run_cycle(
        archive,
        _POLICY,
        _GATE,
        knmi_refresh.variables,
        knmi_refresh.acquire_ticks,
        clock=_utc_now,
        sleep=time.sleep,
        budget=budget,
        expected_group=expected,
        proceed=lambda: time_integrity.permits(Operation.ACQUIRE),
        may_prune=lambda: time_integrity.permits(Operation.PRUNE),
    )
    print(f"Provider requests {result.requests}")
    print_request_accounting(result.unrecorded, result.undispatched)
    for outcome in result.outcomes:
        _print_outcome(outcome)
    if result.stopped is not None:
        _print_stop(result.stopped)
    if time_integrity.permits(Operation.PRUNE):
        print(f"Pruned records {result.pruned}")
    else:
        print("Retention skipped: pruning needs a trusted clock. Nothing was deleted.")
    _print_counts(archive, _utc_now())
    if result.retention_refusal is not None:
        # Acquisition committed and stays counted, but the run did not finish
        # safely: report the refusal and exit with the clock status.
        raise result.retention_refusal
    if result.stopped is not None and result.stopped.decision == "clock-untrusted":
        return REFUSED
    refused = result.stopped is not None and result.stopped.decision in (
        "group-mismatch",
        "group-unavailable",
    )
    return int(
        refused or any(outcome.result != "stored" for outcome in result.outcomes)
    )


def print_request_accounting(unrecorded: int, undispatched: int) -> None:
    """Say what happened to requests that did not end in a stored outcome.

    A request counts as made once the provider callback ran, and stays counted
    whatever became of its response. A reservation whose dispatch was refused
    counts as no request: the provider was never contacted.
    """
    if unrecorded:
        print(
            f"Unrecorded responses {unrecorded}: these requests were made and are"
            " counted above, but the clock stopped being trustworthy before the"
            " response or failure could be stored. Nothing was stored for them and"
            " their reservations stay until they expire."
        )
    if undispatched:
        print(
            f"Reserved but not dispatched {undispatched}: the clock stopped being"
            " trustworthy after the reservation committed, so no provider request"
            " was made. The reservation and the provider gate stay held until they"
            " expire; no request allowance was restored."
        )


def _print_outcome(outcome: WorkOutcome) -> None:
    ticks = ", ".join(
        f"{name} {count}" for name, count in sorted(outcome.ticks.items())
    )
    span = _time(outcome.first)
    if outcome.last != outcome.first:
        span += f" to {_time(outcome.last)}"
    print(
        safe_label(
            f"Request  {outcome.station_id}  {span}  priority {PRIORITIES[outcome.priority]}"
            f"  result {outcome.result}  ticks {ticks or 'none'}"
        )
    )
    if outcome.result in (
        "credentials-rejected",
        "access-denied",
        "configuration-required",
    ):
        print(
            "Intervention required. Correct the KNMI EDR key or access, then rerun after backoff."
        )
    elif outcome.result == "invalid-scope":
        print(
            "Intervention required. Check the station and parameters for future receipts."
        )


def _print_stop(stopped: ClaimResult) -> None:
    if stopped.decision == "idle":
        print(f"No eligible work.  Next work due {_time(stopped.next_due)}")
        return
    if stopped.decision == "clock-untrusted":
        print(
            "Stopped: the clock stopped being trustworthy during this run."
            "  No further request was started. Check time-status, then rerun."
        )
        return
    if stopped.decision in ("group-mismatch", "group-unavailable"):
        reason = (
            "another group would be served now"
            if stopped.decision == "group-mismatch"
            else "no work is eligible now"
        )
        print(
            f"Confirmation refused: {reason}. Nothing was requested or reserved."
            "  Run the preview again and confirm the new group."
        )
        return
    opens = stopped.gate.opens_at if stopped.gate is not None else None
    health = stopped.gate.health if stopped.gate is not None else "unknown"
    print(
        f"Deferred by the shared KNMI request gate ({stopped.decision}).  "
        f"Source health {health}  Next request allowed {_time(opens)}"
    )


def _preview(archive: ObservationArchive, budget: int) -> int:
    print("Provider requests 0  Preview only. Use --execute to run one cycle.")
    if not archive.path.exists():
        print("No archive yet. Receive notifications first.")
        return 0
    now = _utc_now()
    items = archive.pending_work(_POLICY.max_pending_work)
    groups = plan_groups(items, now, _POLICY)
    gate = archive.source_gate(knmi_refresh.SOURCE, now)
    print(
        f"Shared KNMI request gate {gate.decision}  Source health {gate.health}"
        f"  Next request allowed {_time(gate.opens_at)}"
    )
    remaining = list(groups)
    streak = archive.priority_streak(knmi_refresh.SOURCE)
    for slot in range(budget):
        if not remaining:
            break
        last_slot = budget > 1 and slot == budget - 1
        by_streak = streak >= _POLICY.priority_streak
        group, served_longest = select_group(
            remaining, streak, _POLICY, oldest=last_slot
        )
        remaining.remove(group)
        streak = 0 if served_longest else streak + 1
        reason = (
            "fairness slot"
            if last_slot
            else "fairness streak"
            if by_streak
            else "priority"
        )
        print(_group_line(group, f"Planned request {slot + 1} ({reason})"))
    if not groups:
        print("No eligible work now.")
    print(f"Eligible groups {len(groups)}  Budget {budget}")
    _print_counts(archive, now)
    return 0


def _print_counts(archive: ObservationArchive, now: datetime) -> None:
    summary = archive.collection_summary(notifications.SOURCE, now, _POLICY)
    work = summary.work
    order = (
        "eligible",
        "coalescing",
        "retry-wait",
        "in-progress",
        "interrupted",
        "future",
        "completed",
        "incomplete",
        "invalid",
    )
    pending = sum(work.get(name, 0) for name in order[:6])
    print(
        f"Work pending {pending}  "
        + "  ".join(f"{name} {work.get(name, 0)}" for name in order)
    )
    print(f"Next work due {_time(summary.next_due)}")


def _status(args: argparse.Namespace, archive: ObservationArchive) -> int:
    if type(args.limit) is not int or not 1 <= args.limit <= _MAX_STATUS_LIMIT:
        print(f"Choose a limit from 1 to {_MAX_STATUS_LIMIT}.", file=sys.stderr)
        return 2
    now = _utc_now()
    summary = archive.collection_summary(notifications.SOURCE, now, _POLICY)
    session = summary.session
    if session is None:
        print("Receiver  no production session recorded")
    else:
        present = {None: "unknown", True: "yes", False: "no"}[session.session_present]
        print(
            f"Receiver  last connected {_time(session.connected_at)}"
            f"  broker session present {present}"
            f"  subscription recorded {_time(session.subscribed_at)}"
        )
    if session is not None:
        print(
            f"Continuity  session gap awaiting reconciliation since {_time(session.gap_since)}"
            f"  consecutive connection failures {session.failures}"
            f" ({session.failure_kind or 'none'})  last failure {_time(session.failed_at)}"
            f"  connections held until {_time(session.hold_until)}"
        )
    print_recovery_progress(archive)
    print(
        f"Events {summary.events}  Pending {summary.pending_events}"
        f"  Settled {summary.events - summary.pending_events}"
        f"  Deliveries {summary.deliveries}  Duplicates {summary.duplicate_deliveries}"
        f"  Conflicts {summary.conflicts}"
        f"  Rejected {session.rejected if session is not None else 0}"
    )
    gate = archive.source_gate(knmi_refresh.SOURCE, now)
    print(
        f"Shared KNMI request gate {gate.decision}  Source health {gate.health}"
        f"  Next request allowed {_time(gate.opens_at)}"
    )
    _print_counts(archive, now)
    print(
        f"Retention {_POLICY.retention.days} days  Prunable events {summary.prunable_events}"
        f"  Event target {_POLICY.max_retained_events}  Admission limit {_POLICY.event_admission_limit}"
    )
    pending = archive.pending_work(args.limit)
    for item in pending:
        print(_item_line(item, now))
    for item in archive.recent_work(args.limit):
        print(_item_line(item, now))
    return 0


def print_recovery_progress(archive: ObservationArchive) -> None:
    progress = archive.recovery_progress(knmi_refresh.SOURCE)
    streak = archive.priority_streak(knmi_refresh.SOURCE)
    print(
        f"Recovery  scopes {len(progress)}"
        f"  priority streak {streak} of {_POLICY.priority_streak}"
    )
    for scope in progress:
        line = (
            f"Recovery scope  {scope.station_id}  {','.join(scope.parameters)}"
            f"  coverage since {_time(scope.coverage_start)}"
            f"  next scan from {_time(scope.cursor)}"
            f"  last scan {_time(scope.scanned_at)}"
        )
        if scope.sweep is not None:
            line += (
                f"  sweep pending {_time(scope.sweep[0])} to {_time(scope.sweep[1])}"
            )
        print(safe_label(line))
        if scope.unresolved is not None:
            print(
                safe_label(
                    f"Unresolved older range  {scope.station_id}  {','.join(scope.parameters)}"
                    f"  {_time(scope.unresolved[0])} to {_time(scope.unresolved[1])}"
                    "  outside automatic recovery: use a managed historical import"
                )
            )


def _item_line(item: WorkItem, now: datetime) -> str:
    condition = item.condition(now)
    timing = (
        f"due {_time(item.due_at)}"
        if item.state == "pending"
        else f"finished {_time(item.finished_at)}"
    )
    return safe_label(
        f"{condition:<11}  {item.station_id}  {','.join(item.parameters)}"
        f"  valid {_time(item.valid_at)}  {item.motivation}"
        f"  priority {PRIORITIES[item.priority(now, _POLICY)]}"
        f"  attempts {item.attempts}  last result {item.result or 'none'}  {timing}"
    )
