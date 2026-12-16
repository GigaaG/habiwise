"""Inspect a local observation archive or explicitly retrieve selected stations."""

import argparse
import os
import sys
import time
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from habiwise import (
    _credentials as credentials,
)
from habiwise import (
    _event_cli,
    _recovery_cli,
    _time_cli,
    knmi_edr,
    knmi_notifications,
    knmi_refresh,
    provider_refresh,
    time_integrity,
    wow,
    wow_history,
)
from habiwise._cli import REFUSED, SafeArgumentParser, iso_timestamp
from habiwise._weather_cli import report_error, safe_label, utc_timestamp
from habiwise.observation_archive import (
    DEFAULT_ARCHIVE_PATH,
    MAX_PAGE_SIZE,
    PAGE_SIZE,
    ArchiveCounts,
    ArchivedObservation,
    ArchiveError,
    ArchiveStats,
    HistoricalChunk,
    IngestionStats,
    ObservationArchive,
    variable_id,
    variables_by_id,
)
from habiwise.time_integrity import Operation
from habiwise.weather_observations import StationIdentity

_VARIABLES = variables_by_id()
_DEFAULT_REQUEST_BUDGET = 25
_MAX_REQUEST_BUDGET = 100
_MAX_PLANNED_REQUESTS = 2_000
_MAX_HISTORICAL_STATIONS = 16


def _page_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--limit",
        type=int,
        default=PAGE_SIZE,
        help=f"maximum results (default {PAGE_SIZE}, maximum {MAX_PAGE_SIZE})",
    )
    parser.add_argument("--offset", type=int, default=0, help="skip this many results")


def _parser() -> argparse.ArgumentParser:
    parser = SafeArgumentParser(description=__doc__)
    parser.add_argument(
        "--database",
        type=Path,
        default=DEFAULT_ARCHIVE_PATH,
        metavar="PATH",
        help=f"local SQLite file (default {DEFAULT_ARCHIVE_PATH})",
    )
    parser.add_argument(
        "--trust-clock",
        action="store_true",
        help="accept an unverifiable clock for this run (see docs/time-integrity.md)",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="initialize or verify a local archive")
    stats = commands.add_parser("stats", help="show archive counts offline")
    stats.add_argument(
        "--lightweight", action="store_true", help="skip counting observation revisions"
    )
    stations = commands.add_parser("stations", help="list archived stations offline")
    _page_options(stations)

    query = commands.add_parser(
        "query", help="query a bounded UTC validity range offline"
    )
    query.add_argument("--provider", required=True, help="exact provider namespace")
    query.add_argument("--station", required=True, help="exact station ID")
    query.add_argument(
        "--start", required=True, type=iso_timestamp, help="inclusive ISO timestamp"
    )
    query.add_argument(
        "--end", required=True, type=iso_timestamp, help="exclusive ISO timestamp"
    )
    query.add_argument("--variable", choices=_VARIABLES, help="filter by variable ID")
    query.add_argument(
        "--as-of", type=iso_timestamp, help="inclusive ISO archive availability cutoff"
    )
    query.add_argument(
        "--history", action="store_true", help="include earlier revisions"
    )
    _page_options(query)

    knmi = commands.add_parser(
        "ingest-knmi", help="fetch the KNMI catalogue and one bounded station series"
    )
    knmi.add_argument("--station", required=True, help="exact KNMI EDR location ID")
    knmi.add_argument(
        "--hours",
        type=int,
        default=knmi_edr.DEFAULT_HOURS,
        help=f"recent window (default {knmi_edr.DEFAULT_HOURS}, maximum {knmi_edr.MAX_HOURS} hours)",
    )
    knmi.add_argument(
        "--parameters",
        default=",".join(knmi_edr.DEFAULT_PARAMETERS),
        help=f"comma-separated IDs from {', '.join(knmi_edr.SUPPORTED_PARAMETERS)}",
    )
    for command, help_text in (
        ("refresh-knmi", "preview or explicitly run one KNMI refresh cycle"),
        ("refresh-status", "inspect local KNMI freshness and refresh state"),
    ):
        refresh = commands.add_parser(command, help=help_text)
        refresh.add_argument(
            "--station",
            action="append",
            required=True,
            help="exact KNMI EDR location ID (repeatable)",
        )
        refresh.add_argument(
            "--parameters",
            required=True,
            help=f"comma-separated IDs from {', '.join(knmi_refresh.PARAMETERS)}",
        )
        if command == "refresh-knmi":
            refresh.add_argument(
                "--execute", action="store_true", help="allow eligible requests to KNMI"
            )
    historical = commands.add_parser(
        "import-knmi",
        help="preview or explicitly import selected historical KNMI records",
    )
    historical.add_argument(
        "--station",
        action="append",
        required=True,
        help="exact location ID (repeatable)",
    )
    historical.add_argument(
        "--parameters",
        required=True,
        help=f"comma-separated IDs from {', '.join(knmi_edr.SUPPORTED_PARAMETERS)}",
    )
    historical.add_argument(
        "--start", required=True, type=iso_timestamp, help="inclusive ISO timestamp"
    )
    historical.add_argument(
        "--end", required=True, type=iso_timestamp, help="exclusive ISO timestamp"
    )
    historical.add_argument(
        "--execute",
        action="store_true",
        help="run the import (default previews offline)",
    )
    historical.add_argument(
        "--refresh", action="store_true", help="request completed chunks again"
    )
    historical.add_argument(
        "--max-requests",
        type=int,
        default=_DEFAULT_REQUEST_BUDGET,
        help=f"network attempt budget (default {_DEFAULT_REQUEST_BUDGET}, maximum {_MAX_REQUEST_BUDGET})",
    )
    wow_parser = commands.add_parser(
        "ingest-wow", help="fetch one WOW snapshot and archive selected stations"
    )
    wow_parser.add_argument(
        "--station",
        action="append",
        required=True,
        help="exact WOW site ID (repeatable)",
    )
    inspect_wow = commands.add_parser(
        "inspect-wow", help="inspect a local WOW gzip header or bounded station sample"
    )
    inspect_wow.add_argument(
        "--file", type=Path, required=True, help="local monthly gzip file"
    )
    inspect_wow.add_argument(
        "--sample-rows",
        type=int,
        default=0,
        help=f"sample up to {wow_history.MAX_SAMPLE_ROWS} rows for station IDs",
    )
    historical_wow = commands.add_parser(
        "import-wow", help="preview or import a local monthly WOW gzip artifact"
    )
    historical_wow.add_argument(
        "--file", type=Path, required=True, help="local monthly gzip file"
    )
    historical_wow.add_argument(
        "--month", required=True, help="artifact month in YYYY-MM form"
    )
    historical_wow.add_argument(
        "--station",
        action="append",
        required=True,
        help="WOW station UUID (repeatable)",
    )
    historical_wow.add_argument(
        "--variables",
        required=True,
        help=f"comma-separated IDs from {', '.join(wow_history.SUPPORTED_VARIABLES)}",
    )
    historical_wow.add_argument(
        "--version-doi", help="verified version-specific DOI, if known"
    )
    historical_wow.add_argument(
        "--acquired-at",
        type=iso_timestamp,
        help="verified acquisition time of the file, if known",
    )
    historical_wow.add_argument(
        "--published-at",
        type=iso_timestamp,
        help="verified source publication time, if known",
    )
    historical_wow.add_argument(
        "--execute", action="store_true", help="fingerprint and import the file"
    )
    _event_cli.add_commands(commands)
    _recovery_cli.add_commands(commands)
    _time_cli.add_commands(commands)
    return parser


def _ingest_knmi(
    archive: ObservationArchive,
    station_id: str,
    hours: int,
    parameters: tuple[str, ...],
) -> IngestionStats:
    archive.initialize()
    identity = StationIdentity(knmi_edr.PROVIDER, station_id)
    catalogue = knmi_edr.fetch_station_catalogue()
    station = next(
        (record for record in catalogue.stations if record.identity == identity), None
    )
    if station is None:
        raise ArchiveError("The selected KNMI station is absent from the catalogue.")
    result = knmi_edr.fetch_observations(station_id, hours=hours, parameters=parameters)
    return archive.ingest(
        (station,), result.observations, station_retrieved_at=catalogue.retrieved_at
    )


def _show_time(instant: datetime | None) -> str:
    return utc_timestamp(instant) if instant is not None else "none"


def _utc_now() -> datetime:
    return time_integrity.now()


def _refresh_knmi(args: argparse.Namespace, archive: ObservationArchive) -> int:
    scopes = knmi_refresh.scopes(
        args.station, tuple(part.strip() for part in args.parameters.split(","))
    )
    execute = args.command == "refresh-knmi" and args.execute
    enabled = knmi_refresh.enabled()
    policy = knmi_refresh.POLICY
    if execute:
        rows = provider_refresh.run_cycle(
            archive,
            scopes,
            policy,
            knmi_refresh.acquire,
            enabled=enabled,
            clock=_utc_now,
        )
    else:
        rows = provider_refresh.inspect(
            archive, scopes, policy, now=_utc_now(), enabled=enabled
        )
    print(f"Provider requests  {sum(row.attempted for row in rows)}")
    for row in rows:
        station = safe_label(row.scope.station.station_id)
        state = row.state
        print(
            f"KNMI {station}  decision {row.decision}  freshness {row.freshness}"
            f"  source health {row.source_health}  last result {row.last_result}"
        )
        print(
            f"  Last scope attempt {_show_time(state.last_attempt)}"
            f"  Last accepted response {_show_time(state.last_response)}"
        )
        print(
            f"  Last station attempt {_show_time(state.last_station_attempt)}"
            f"  Last source attempt {_show_time(state.source_attempt)}"
            f"  Request gate {_show_time(row.next_request)}"
        )
        for parameter, reading in zip(
            row.scope.parameters, state.readings, strict=True
        ):
            if reading is None:
                print(f"  {parameter}  no usable observation")
            else:
                print(
                    f"  {parameter}  valid {_show_time(reading.valid_at)}"
                    f"  available {_show_time(reading.available_at)}"
                )
    if any(row.decision == "dispatch-refused" for row in rows):
        print(
            "Reserved but not dispatched: the clock stopped being trustworthy after"
            " the reservation committed, so no provider request was made for the"
            " scope marked dispatch-refused. Its reservation stays held until it"
            " expires; no request allowance was restored. Check time-status, then"
            " rerun.",
            file=sys.stderr,
        )
        return REFUSED
    return int(
        any(row.attempted and row.decision not in ("stored", "empty") for row in rows)
    )


def _ingest_wow(archive: ObservationArchive, station_ids: list[str]) -> IngestionStats:
    archive.initialize()
    selected = {StationIdentity(wow.PROVIDER, station_id) for station_id in station_ids}
    snapshot = wow.fetch_snapshot()
    stations = tuple(
        station for station in snapshot.stations if station.identity in selected
    )
    if {station.identity for station in stations} != selected:
        raise ArchiveError(
            "At least one selected WOW station is absent from the snapshot."
        )
    observations = (item for item in snapshot.observations if item.station in selected)
    return archive.ingest(
        stations, observations, station_retrieved_at=snapshot.retrieved_at
    )


def _historical_plan(args: argparse.Namespace) -> list[HistoricalChunk]:
    start, end = knmi_edr.historical_period(args.start, args.end)
    parameters = tuple(part.strip() for part in args.parameters.split(","))
    stations = sorted(set(args.station))
    if len(stations) != len(args.station) or len(stations) > _MAX_HISTORICAL_STATIONS:
        raise knmi_edr.KnmiConfigurationError(
            f"Choose up to {_MAX_HISTORICAL_STATIONS} distinct stations."
        )
    if not 1 <= args.max_requests <= _MAX_REQUEST_BUDGET:
        raise knmi_edr.KnmiConfigurationError(
            f"Choose a request budget from 1 to {_MAX_REQUEST_BUDGET}."
        )
    for station in stations:
        knmi_edr.validate_selection(station, parameters)
    window = knmi_edr.HISTORY_WINDOW
    blocks, remainder = divmod(end - start, window)
    if (blocks + bool(remainder)) * len(stations) > _MAX_PLANNED_REQUESTS:
        raise knmi_edr.KnmiConfigurationError(
            f"Choose a scope of at most {_MAX_PLANNED_REQUESTS} chunks."
        )
    return [
        HistoricalChunk(
            knmi_edr.COLLECTION,
            knmi_edr.DATASET_VERSION,
            StationIdentity(knmi_edr.PROVIDER, station),
            start + window * block,
            min(start + window * (block + 1), end),
            parameters,
        )
        for block in range(blocks + bool(remainder))
        for station in stations
    ]


def _import_knmi(args: argparse.Namespace, archive: ObservationArchive) -> int:
    try:
        plan = _historical_plan(args)
    except knmi_edr.KnmiConfigurationError as error:
        report_error(error)
        return 2
    try:
        completed = archive.completed_chunks(plan) if archive.path.exists() else set()
    except OSError:
        raise ArchiveError(
            "Archive access failed. Check the file and permissions."
        ) from None
    pending = (
        plan if args.refresh else [chunk for chunk in plan if chunk not in completed]
    )
    stations = sorted({chunk.station.station_id for chunk in plan})
    print(
        safe_label(
            f"KNMI stations {', '.join(stations)}  Parameters {', '.join(plan[0].parameters)}"
        )
    )
    print(
        f"Inclusive start {utc_timestamp(plan[0].start)}  Exclusive end {utc_timestamp(plan[-1].end)}"
    )
    print(
        f"Total chunks {len(plan)}  Previously processed {len(completed)}  Pending requests {len(pending)}  Budget {args.max_requests}",
        flush=True,
    )
    if not args.execute or not pending:
        return 0
    if args.refresh and len(pending) > args.max_requests:
        print(
            "Use a smaller refresh scope or a larger request budget.", file=sys.stderr
        )
        return 2
    knmi_edr.configured_api_key()
    archive.initialize()
    attempted = processed = skipped = inserted = revisions = receipts = 0
    deferred: provider_refresh.GateStatus | None = None
    source, policy = knmi_refresh.SOURCE, knmi_refresh.POLICY
    try:
        for chunk in pending[: args.max_requests]:
            claim = provider_refresh.reserve_source(
                archive, source, policy, clock=_utc_now, sleep=time.sleep
            )
            if not claim.reserved or claim.attempted_at is None:
                deferred = claim
                break
            claimed_at = claim.attempted_at
            attempted += 1
            print(
                safe_label(
                    f"Request {attempted}  {chunk.station.station_id}  {utc_timestamp(chunk.start)} to {utc_timestamp(chunk.end)} (exclusive)"
                ),
                flush=True,
            )
            started = time_integrity.transports()
            try:
                # The reservation above is no authority to dispatch now.
                time_integrity.check_dispatch(Operation.ACQUIRE, "import_dispatch")
                result = knmi_edr.fetch_history(
                    chunk.station.station_id,
                    chunk.start,
                    chunk.end,
                    parameters=chunk.parameters,
                )
            except time_integrity.DispatchRefused:
                # The claim stays held, never released early. It counts as a
                # request unless the refusal came before any transport work.
                if time_integrity.transports() == started:
                    attempted -= 1
                raise
            except knmi_edr.KnmiConfigurationError:
                attempted -= 1
                archive.release_source(
                    source,
                    claimed_at,
                    provider_refresh.RefreshCompletion(
                        "not-requested", claim.gate.health
                    ),
                )
                raise
            except knmi_edr.KnmiProviderError as error:
                failure = knmi_refresh.provider_failure(error)
                archive.release_source(
                    source,
                    claimed_at,
                    provider_refresh.source_failure(
                        failure, claim.gate.failures, _utc_now(), policy
                    )
                    if failure.source_wide
                    else provider_refresh.RefreshCompletion(failure.reason, "failed"),
                )
                raise
            try:
                stats = archive.import_chunk(
                    chunk,
                    result.observations,
                    acquired_at=result.retrieved_at,
                    refresh=args.refresh,
                    source_claim=(source, claimed_at),
                )
            except ArchiveError:
                with suppress(ArchiveError):
                    archive.release_source(
                        source,
                        claimed_at,
                        provider_refresh.RefreshCompletion(
                            "archive-error", "ok", response_at=result.retrieved_at
                        ),
                    )
                raise
            if stats is None:
                skipped += 1
                print("Another import already processed this chunk.")
                continue
            processed += 1
            inserted += stats.observations_inserted
            revisions += stats.revisions_added
            receipts += stats.retrievals_added
            ticks = (chunk.end - chunk.start) // knmi_edr.HISTORY_STEP
            missing = sum(item.value is None for item in result.observations)
            unavailable = ", ".join(result.unavailable_parameters) or "none"
            print(
                f"Processed {len(result.observations)} rows ({missing} explicit missing), {ticks - result.reported_times} unreported time slots. Omitted parameters {unavailable}."
            )
    finally:
        print(
            f"Attempts {attempted}  Processed {processed}  Skipped {skipped}  Remaining {len(pending) - processed - skipped}"
        )
        print(
            f"New observations {inserted}  New revisions {revisions}  New receipts {receipts}"
        )
    if deferred is not None:
        print(
            f"Deferred by the shared KNMI request gate ({deferred.decision}). "
            f"Next request allowed {_show_time(deferred.opens_at)}. Rerun to resume."
        )
    return 0


def _print_observation(row: ArchivedObservation) -> None:
    item = row.observation
    value = "missing" if item.value is None else str(item.value)
    details = [
        item.aggregation.value,
        f"quality {item.quality}",
        f"first {utc_timestamp(row.first_available_at)}",
        f"last {utc_timestamp(row.last_available_at)}",
    ]
    if row.first_imported_at is not None or row.last_import is not None:
        details.append("first and last reflect archive availability")
    elif (
        row.last_retrieved_at is not None
        and row.last_retrieved_at != row.last_available_at
    ):
        details.append(f"retrieved {utc_timestamp(row.last_retrieved_at)}")
    if row.last_import is not None:
        source = row.last_import
        acquired = (
            utc_timestamp(source.acquired_at)
            if source.acquired_at is not None
            else "unknown"
        )
        published = (
            utc_timestamp(source.published_at)
            if source.published_at is not None
            else "unknown"
        )
        details.extend(
            (
                f"source {source.chunk.source} {source.chunk.dataset_version}",
                f"acquired {acquired}",
                f"published {published}",
            )
        )
        if source.acquisition_kind == "event":
            details.append("acquisition event-driven")
    if row.source_record is not None:
        record = row.source_record
        details.extend(
            (
                f"source UUID {record.source_uuid}",
                f"provider received {utc_timestamp(record.received_at)}",
                f"provider updated {utc_timestamp(record.updated_at)}",
            )
        )
        if row.last_import is not None and row.last_import.fingerprint is not None:
            details.append(f"artifact SHA-256 {row.last_import.fingerprint}")
    if item.interval is not None:
        if item.interval.start is not None:
            details.append(f"interval start {utc_timestamp(item.interval.start)}")
        if item.interval.end is not None:
            details.append(f"interval end {utc_timestamp(item.interval.end)}")
        if item.interval.duration is not None:
            details.append(f"duration {item.interval.duration}")
    print(
        safe_label(
            f"{utc_timestamp(item.valid_at)}  {variable_id(item.variable)} {value} "
            f"{item.unit}  ({', '.join(details)})"
        )
    )


def _print_counts(stats: ArchiveCounts | ArchiveStats | IngestionStats) -> None:
    for name, value in asdict(stats).items():
        print(f"{name.replace('_', ' ').capitalize()}  {value}")


def _import_wow_history(args: argparse.Namespace, archive: ObservationArchive) -> int:
    try:
        chunks = wow_history.selection(
            args.month, args.station, args.variables, args.version_doi
        )
    except wow_history.WowHistoryError as error:
        report_error(error)
        return 2
    info = wow_history.inspect(args.file, variables=chunks[0].parameters)
    print(
        f"WOW artifact month {args.month}  Stations {len(chunks)}  Variables {', '.join(chunks[0].parameters)}"
    )
    print(
        f"Header columns {info.columns}  Compressed bytes {info.compressed_bytes}  Dataset version {chunks[0].dataset_version}"
    )
    if not args.execute:
        print(
            "Header preview only. Use --execute for fingerprinting and a full scan of pending selections."
        )
        return 0

    def progress(counts: wow_history.ScanCounts) -> None:
        print(
            f"Scanned rows {counts.scanned_rows}  Selected rows {counts.selected_rows}  Expanded bytes {counts.expanded_bytes}",
            flush=True,
        )

    print("Fingerprinting the local compressed artifact.", flush=True)
    stats, counts, fingerprint, size = wow_history.import_file(
        archive,
        args.file,
        chunks,
        acquired_at=args.acquired_at,
        published_at=args.published_at,
        progress=progress,
    )
    print(f"Artifact SHA-256 {fingerprint}  Compressed bytes {size}")
    if stats.chunks == 0:
        print("Already processed. Zero rows rescanned and zero new receipts.")
        return 0
    progress(counts)
    print(
        f"Completed station scopes {stats.chunks}  New observations {stats.observations_inserted}  New revisions {stats.revisions_added}"
    )
    print(
        f"New receipts {stats.receipts_added}  Duplicate receipts {stats.duplicate_receipts}  Selected missing values {counts.explicit_missing}"
    )
    return 0


def _run(args: argparse.Namespace, archive: ObservationArchive) -> int:
    if args.command in _event_cli.COMMANDS:
        return _event_cli.run(args, archive)
    if args.command in _recovery_cli.COMMANDS:
        return _recovery_cli.run(args, archive)
    if args.command in ("refresh-knmi", "refresh-status"):
        return _refresh_knmi(args, archive)
    if args.command == "import-knmi":
        return _import_knmi(args, archive)
    if args.command == "import-wow":
        return _import_wow_history(args, archive)
    if args.command == "inspect-wow":
        if not 0 <= args.sample_rows <= wow_history.MAX_SAMPLE_ROWS:
            print(
                f"Choose a sample size from 0 to {wow_history.MAX_SAMPLE_ROWS} rows.",
                file=sys.stderr,
            )
            return 2
        info = wow_history.inspect(args.file, sample_rows=args.sample_rows)
        print(
            f"Header columns {info.columns}  Compressed bytes {info.compressed_bytes}"
        )
        print(f"Available variables {', '.join(info.available_variables) or 'none'}")
        if args.sample_rows:
            print(f"Sampled rows {info.sampled_rows}. Station IDs in this sample:")
            for station_id in info.stations:
                print(station_id)
        else:
            print("Header inspection only. Use --sample-rows to sample station IDs.")
        return 0
    if args.command == "init":
        archive.initialize()
        print("Archive ready.")
    elif args.command == "stats":
        if args.lightweight:
            _print_counts(archive.lightweight_stats())
            print("Observation revisions  omitted (--lightweight)")
        else:
            _print_counts(archive.stats())
    elif args.command == "stations":
        for identity, station in archive.list_station_entries(
            limit=args.limit, offset=args.offset
        ):
            details = (
                "metadata unknown"
                if station is None
                else f"{station.display_name}  {station.classification}"
            )
            print(safe_label(f"{identity.provider}:{identity.station_id}  {details}"))
    elif args.command == "query":
        if not args.provider.strip() or not args.station.strip():
            print(
                "Provide an exact provider namespace and station ID.", file=sys.stderr
            )
            return 2
        rows = archive.query_observations(
            StationIdentity(args.provider, args.station),
            variable=_VARIABLES.get(args.variable),
            start=args.start,
            end=args.end,
            as_of=args.as_of,
            history=args.history,
            limit=args.limit,
            offset=args.offset,
        )
        for row in rows:
            _print_observation(row)
    else:
        if args.command == "ingest-knmi":
            parameters = tuple(part.strip() for part in args.parameters.split(","))
            if not 1 <= args.hours <= knmi_edr.MAX_HOURS:
                print(
                    f"Choose between 1 and {knmi_edr.MAX_HOURS} hours for --hours.",
                    file=sys.stderr,
                )
                return 2
            if len(set(parameters)) != len(parameters) or any(
                parameter not in knmi_edr.SUPPORTED_PARAMETERS
                for parameter in parameters
            ):
                print("Choose distinct supported KNMI parameter IDs.", file=sys.stderr)
                return 2
            if not args.station.strip():
                print("Provide an exact KNMI station ID.", file=sys.stderr)
                return 2
            stats = _ingest_knmi(archive, args.station, args.hours, parameters)
        else:
            if any(not station_id.strip() for station_id in args.station):
                print("Provide exact WOW station IDs.", file=sys.stderr)
                return 2
            stats = _ingest_wow(archive, args.station)
        _print_counts(stats)
    return 0


def _argument_texts(args: argparse.Namespace) -> list[str]:
    """Collect free-form option values; the command name is parser-defined."""
    texts: list[str] = []
    for name, value in vars(args).items():
        if name == "command":
            continue
        for item in value if isinstance(value, list) else [value]:
            if isinstance(item, (str, os.PathLike)):
                texts.append(os.fspath(item))
    return texts


def main(argv: Sequence[str] | None = None) -> int:
    with credentials.protected_output():
        return _main(argv)


def _main(argv: Sequence[str] | None) -> int:
    args = _parser().parse_args(argv)
    # Before the archive is opened or any provider is selected.
    if credentials.contains_secret(_argument_texts(args)):
        print(credentials.EMBEDDED_KEY_DIAGNOSTIC, file=sys.stderr)
        return 2
    try:
        return _time_cli.run(args, ObservationArchive(args.database), _run)
    except knmi_edr.KnmiCredentialError:
        print(
            "Set a valid HABIWISE_KNMI_EDR_API_KEY in the local environment.",
            file=sys.stderr,
        )
        return 2
    except knmi_edr.KnmiConfigurationError:
        print("Check the KNMI EDR API key and station options.", file=sys.stderr)
        return 2
    except knmi_edr.KnmiProviderError as error:
        retry = error.retry_notice if args.command == "import-knmi" else ""
        print(
            "KNMI EDR could not return usable data. Check provider availability."
            + retry,
            file=sys.stderr,
        )
    except wow.WowProviderError:
        print(
            "WOW could not return a usable snapshot. Check provider availability.",
            file=sys.stderr,
        )
    except ArchiveError as error:
        report_error(error)
    except provider_refresh.RefreshWriteError:
        print(
            "Could not record refresh completion. Inspect the archive before retrying.",
            file=sys.stderr,
        )
    except wow_history.WowHistoryError as error:
        report_error(error)
    except knmi_notifications.NotificationError as error:
        report_error(error)
    except AssertionError:
        raise  # Programming invariants and test guards carry no provider text.
    except Exception as error:
        # Last resort. Unclassified errors can carry provider or library text, so
        # only the exception type is shown.
        print(
            f"Unexpected {type(error).__name__}. Details are withheld because they "
            "may contain credentials.",
            file=sys.stderr,
        )
        return 1
    except KeyboardInterrupt:
        if args.command == "collect-knmi":
            print(
                "Collection interrupted. Received notifications and admitted work "
                "are durable. Claimed work becomes eligible again after its "
                "reservation expires. Check event-status before retrying.",
                file=sys.stderr,
            )
            return 130
        if args.command == "process-knmi":
            print(
                "Processing interrupted. Claimed work becomes eligible again after "
                "its reservation expires. Check event-status before retrying.",
                file=sys.stderr,
            )
            return 130
        if args.command == "refresh-knmi":
            print("Refresh interrupted. Check status before retrying.", file=sys.stderr)
            return 130
        if args.command == "import-wow":
            print(
                "WOW import interrupted. Rerun the same scope to check completion.",
                file=sys.stderr,
            )
            return 130
        if args.command != "import-knmi":
            raise
        print(
            "Import interrupted. Completed chunks remain in the archive.",
            file=sys.stderr,
        )
        return 130
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
