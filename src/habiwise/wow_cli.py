"""Inspect one recent WOW station snapshot on demand."""

import sys
from collections import Counter
from collections.abc import Sequence
from datetime import datetime

from habiwise import wow
from habiwise._cli import SafeArgumentParser
from habiwise.weather_observations import StationClassification


def _utc(instant: datetime) -> str:
    return instant.isoformat().replace("+00:00", "Z")


def _print_summary(snapshot: wow.WowSnapshot) -> None:
    classifications = Counter(station.classification for station in snapshot.stations)
    available = [item for item in snapshot.observations if item.value is not None]
    coverage = Counter(item.variable for item in available)
    print(f"Source {wow.PROVIDER} (KNMI / KMI)  {wow.ENDPOINT}")
    print(f"Retrieved {_utc(snapshot.retrieved_at)}")
    print(
        f"{len(snapshot.stations)} stations from {snapshot.received_features} features"
        f" ({classifications[StationClassification.OFFICIAL]} official, "
        f"{classifications[StationClassification.COMMUNITY]} community, "
        f"{classifications[StationClassification.UNKNOWN]} unknown)"
    )
    print(
        f"{len(snapshot.observations)} normalized observations ({len(available)} with values)"
    )
    print(
        f"{snapshot.missing_values} missing values, {snapshot.invalid_values} invalid values, "
        f"{snapshot.unsupported_values} unsupported fields"
    )
    print(
        f"{snapshot.invalid_features} invalid features, {snapshot.duplicate_features} duplicate features, "
        f"{snapshot.unusable_measurement_records} stations with unusable measurement records"
    )
    if available:
        oldest = min(item.valid_at for item in available)
        newest = max(item.valid_at for item in available)
        print(
            f"Oldest measurement {_utc(oldest)}  |  Newest measurement {_utc(newest)}"
        )
    else:
        print("No measurement values available.")
    print("Variable coverage (stations with values / stations returned)")
    for variable in wow.SUPPORTED_VARIABLES:
        print(
            f"  {variable.value[0]} ({variable.unit}) {coverage[variable]}/{len(snapshot.stations)}"
        )


def _print_station(snapshot: wow.WowSnapshot, station_id: str) -> int:
    station = next(
        (
            station
            for station in snapshot.stations
            if station.identity.station_id == station_id
        ),
        None,
    )
    if station is None:
        print("The requested station is absent from this snapshot.", file=sys.stderr)
        return 1
    # Provider display names, IDs and arbitrary metadata stay out of terminal output.
    print(f"Selected station ({station.classification})")
    observations = [
        item for item in snapshot.observations if item.station == station.identity
    ]
    if not observations:
        print("No normalized observations available for this station.")
    for item in observations:
        value = "missing" if item.value is None else f"{item.value:g}"
        print(f"{_utc(item.valid_at)}  {item.variable.value[0]}  {value} {item.unit}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = SafeArgumentParser(description=__doc__)
    parser.add_argument(
        "--station", metavar="SITE_ID", help="inspect this exact ID within the snapshot"
    )
    args = parser.parse_args(argv)
    try:
        snapshot = wow.fetch_snapshot()
    except wow.WowProviderError as error:
        print(str(error), file=sys.stderr)
        return 1
    _print_summary(snapshot)
    return _print_station(snapshot, args.station) if args.station is not None else 0


if __name__ == "__main__":
    raise SystemExit(main())
