"""Inspect a local observation archive or explicitly retrieve selected stations."""

import argparse
import sys
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Never

from habiwise import knmi_edr, wow
from habiwise._weather_cli import safe_label, utc_timestamp
from habiwise.observation_archive import (
    DEFAULT_ARCHIVE_PATH,
    MAX_PAGE_SIZE,
    PAGE_SIZE,
    ArchivedObservation,
    ArchiveError,
    ArchiveStats,
    IngestionStats,
    ObservationArchive,
    variable_id,
    variables_by_id,
)
from habiwise.weather_observations import StationIdentity

_VARIABLES = variables_by_id()


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        # argparse errors can echo arbitrary input, including a private path.
        self.print_usage(sys.stderr)
        self.exit(2, "Invalid command or arguments. See --help for usage.\n")


def _instant(value: str) -> datetime:
    try:
        instant = datetime.fromisoformat(value)
        if instant.utcoffset() is not None:
            return instant
    except ValueError:
        pass
    raise argparse.ArgumentTypeError(
        "Use an ISO timestamp with an explicit UTC offset."
    )


def _page_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--limit",
        type=int,
        default=PAGE_SIZE,
        help=f"maximum results (default {PAGE_SIZE}, maximum {MAX_PAGE_SIZE})",
    )
    parser.add_argument("--offset", type=int, default=0, help="skip this many results")


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(description=__doc__)
    parser.add_argument(
        "--database",
        type=Path,
        default=DEFAULT_ARCHIVE_PATH,
        metavar="PATH",
        help=f"local SQLite file (default {DEFAULT_ARCHIVE_PATH})",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="initialize or verify a local archive")
    commands.add_parser("stats", help="show archive counts offline")
    stations = commands.add_parser("stations", help="list archived stations offline")
    _page_options(stations)

    query = commands.add_parser(
        "query", help="query a bounded UTC validity range offline"
    )
    query.add_argument("--provider", required=True, help="exact provider namespace")
    query.add_argument("--station", required=True, help="exact station ID")
    query.add_argument(
        "--start", required=True, type=_instant, help="inclusive ISO timestamp"
    )
    query.add_argument(
        "--end", required=True, type=_instant, help="exclusive ISO timestamp"
    )
    query.add_argument("--variable", choices=_VARIABLES, help="filter by variable ID")
    query.add_argument("--as-of", type=_instant, help="inclusive ISO retrieval cutoff")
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
    wow_parser = commands.add_parser(
        "ingest-wow", help="fetch one WOW snapshot and archive selected stations"
    )
    wow_parser.add_argument(
        "--station",
        action="append",
        required=True,
        help="exact WOW site ID (repeatable)",
    )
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


def _print_observation(row: ArchivedObservation) -> None:
    item = row.observation
    value = "missing" if item.value is None else str(item.value)
    details = [
        item.aggregation.value,
        f"quality {item.quality}",
        f"first {utc_timestamp(row.first_retrieved_at)}",
        f"last {utc_timestamp(row.last_retrieved_at)}",
    ]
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


def _print_counts(stats: ArchiveStats | IngestionStats) -> None:
    for name, value in asdict(stats).items():
        print(f"{name.replace('_', ' ').capitalize()}  {value}")


def _run(args: argparse.Namespace, archive: ObservationArchive) -> int:
    if args.command == "init":
        archive.initialize()
        print("Archive ready.")
    elif args.command == "stats":
        _print_counts(archive.stats())
    elif args.command == "stations":
        for station in archive.list_stations(limit=args.limit, offset=args.offset):
            print(
                safe_label(
                    f"{station.identity.provider}:{station.identity.station_id}  "
                    f"{station.display_name}  {station.classification}"
                )
            )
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
                    f"Choose between 1 and {knmi_edr.MAX_HOURS} hours.", file=sys.stderr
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


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        return _run(args, ObservationArchive(args.database))
    except knmi_edr.KnmiConfigurationError:
        print("Check the KNMI EDR API key and station options.", file=sys.stderr)
        return 2
    except knmi_edr.KnmiProviderError:
        print(
            "KNMI EDR could not return usable data. Check provider availability.",
            file=sys.stderr,
        )
    except wow.WowProviderError:
        print(
            "WOW could not return a usable snapshot. Check provider availability.",
            file=sys.stderr,
        )
    except ArchiveError as error:
        print(safe_label(str(error), stream=sys.stderr), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
