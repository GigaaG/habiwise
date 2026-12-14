"""Discover and select weather observation stations near a configured home."""

import argparse
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NoReturn

from habiwise import knmi_edr, wow
from habiwise._weather_cli import safe_label, utc_timestamp
from habiwise.startup import ConfigurationError, load_home_profile
from habiwise.weather_observations import (
    StationIdentity,
    WeatherObservation,
    WeatherStation,
)
from habiwise.weather_stations import (
    DEFAULT_MAXIMUM_AGE,
    MeasurementStatus,
    Sector,
    SelectionPolicy,
    StationCandidate,
    StationSelection,
    discover_stations,
    select_stations,
)


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("Invalid command arguments. Use --help for supported options.")


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _identity(value: str) -> StationIdentity:
    provider, separator, station_id = value.partition(":")
    if separator and provider.strip() and station_id.strip():
        return StationIdentity(provider, station_id)
    raise argparse.ArgumentTypeError("Use PROVIDER:STATION_ID for station preferences.")


def _station_label(identity: StationIdentity) -> str:
    return safe_label(f"{identity.provider}:{identity.station_id}")


def _print_candidate(
    candidate: StationCandidate, reason: str, *, verbose: bool
) -> None:
    station, geography = candidate.station, candidate.geography
    sector = geography.sector or "undefined sector"
    counts = Counter(item.status for item in candidate.variables)
    summary = [
        f"recent {len(candidate.recent_variables)}",
        f"missing {counts[MeasurementStatus.MISSING]}",
    ]
    if len(candidate.variables) == counts[MeasurementStatus.UNKNOWN]:
        summary.append("availability unknown")
    elif counts[MeasurementStatus.UNKNOWN]:
        summary.append(f"unknown {counts[MeasurementStatus.UNKNOWN]}")
    for status in (
        MeasurementStatus.STALE,
        MeasurementStatus.INVALID,
        MeasurementStatus.FUTURE,
    ):
        if counts[status]:
            summary.append(f"{status} {counts[status]}")
    print(
        f"  {_station_label(station.identity)}  {safe_label(station.display_name)}"
        f"  |  {station.classification}  |  {geography.distance_km:.2f} km {sector}"
        f"  |  {', '.join(summary)}  |  {reason}"
    )
    if not verbose:
        return
    variables = station.supported_variables
    if variables.value is None:
        print("    Supported variables unknown")
    else:
        labels = ", ".join(sorted(variable.value[0] for variable in variables.value))
        print(f"    Supported variables ({variables.origin}) {labels or 'none'}")
    if not candidate.variables:
        print("    Current measurement availability and freshness unknown")
    for item in candidate.variables:
        timestamp = ""
        if item.source_timestamp is not None:
            timestamp = (
                f" at {utc_timestamp(item.source_timestamp)} ({item.timestamp_basis})"
            )
        recent = ""
        if (
            item.recent_numeric_timestamp is not None
            and item.recent_numeric_timestamp != item.source_timestamp
        ):
            recent = f"; recent numeric record at {utc_timestamp(item.recent_numeric_timestamp)}"
        print(f"    {item.variable.value[0]} {item.status}{timestamp}{recent}")


def _print_coverage(label: str, uncovered: tuple[Sector, ...]) -> None:
    covered = ", ".join(sector for sector in Sector if sector not in uncovered)
    gaps = ", ".join(uncovered)
    print(
        f"{label} {len(Sector) - len(uncovered)}/{len(Sector)} ({covered or 'none'}). Gaps {gaps or 'none'}"
    )


def _print_selection(selection: StationSelection, *, verbose: bool) -> None:
    print(
        "Station discovery · station measurements and availability are separate from weather at home"
    )
    radius = selection.effective_radius_km
    print(f"Effective search radius {radius:.6g} km")
    print(f"Selected stations ({len(selection.selected)})")
    decisions = {
        item.candidate.station.identity: item.reason for item in selection.decisions
    }
    for item in selection.selected:
        _print_candidate(item, decisions[item.station.identity], verbose=verbose)
    _print_coverage("Geographic coverage", selection.uncovered_sectors)
    _print_coverage(
        "Confirmed recent measurement coverage", selection.recent_uncovered_sectors
    )
    if selection.shortfall:
        print(f"Automatic station minimum shortfall {selection.shortfall}")
    for identity in selection.unknown_preferences:
        print(f"No matching station for manual preference {_station_label(identity)}")
    if not verbose:
        return

    selected_ids = {item.station.identity for item in selection.selected}
    outside = 0
    print("Excluded candidates")
    for decision in selection.decisions:
        candidate = decision.candidate
        if candidate.station.identity in selected_ids:
            continue
        if candidate.geography.distance_km <= radius or decision.reason.startswith(
            "manually excluded"
        ):
            _print_candidate(candidate, decision.reason, verbose=True)
        else:
            outside += 1
    print(f"Other candidates outside the effective radius {outside}")


def main(argv: Sequence[str] | None = None) -> int:
    defaults = SelectionPolicy()
    parser = _ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="Local household TOML configuration")
    parser.add_argument("--provider", choices=("both", "knmi", "wow"), default="both")
    parser.add_argument(
        "--radius-km",
        type=float,
        default=defaults.initial_radius_km,
        help="initial search radius in km (default %(default)s)",
    )
    parser.add_argument(
        "--max-radius-km",
        type=float,
        default=defaults.maximum_radius_km,
        help="maximum expansion radius in km (default %(default)s)",
    )
    parser.add_argument(
        "--min-stations",
        type=int,
        default=defaults.desired_minimum,
        help="desired minimum automatic stations (default %(default)s)",
    )
    parser.add_argument(
        "--max-stations",
        type=int,
        default=defaults.target_maximum,
        help="limit for automatic selections (default %(default)s)",
    )
    parser.add_argument(
        "--max-age-minutes",
        type=float,
        default=DEFAULT_MAXIMUM_AGE.total_seconds() / 60,
        help="maximum age for a recent numeric observation (default %(default)s)",
    )
    parser.add_argument(
        "--include",
        action="append",
        type=_identity,
        default=[],
        metavar="PROVIDER:STATION_ID",
        help="include an exact provider-scoped identity (repeatable)",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        type=_identity,
        default=[],
        metavar="PROVIDER:STATION_ID",
        help="exclude an exact provider-scoped identity (repeatable)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="show variable details and exclusion diagnostics",
    )
    args = parser.parse_args(argv)
    try:
        policy = SelectionPolicy(
            args.radius_km, args.max_radius_km, args.min_stations, args.max_stations
        )
        maximum_age = timedelta(minutes=args.max_age_minutes)
        if maximum_age <= timedelta(0):
            raise ValueError("Maximum observation age must be positive.")
    except (ValueError, OverflowError):
        print(
            "Invalid selection options. Check radius, station counts and maximum age with --help.",
            file=sys.stderr,
        )
        return 2

    try:
        profile = load_home_profile(args.config)
    except ConfigurationError:
        print(
            "Cannot load the home profile. Check the configuration file path, permissions and TOML settings.",
            file=sys.stderr,
        )
        return 2
    if profile is None or profile.coordinates is None:
        print(
            "Station discovery requires manual home coordinates or a cached address resolution.",
            file=sys.stderr,
        )
        return 2

    stations: list[WeatherStation] = []
    observations: tuple[WeatherObservation, ...] = ()
    available = []
    if args.provider in ("both", "knmi"):
        try:
            stations.extend(knmi_edr.list_stations())
            available.append("KNMI EDR catalogue")
        except knmi_edr.KnmiConfigurationError:
            print(
                "KNMI catalogue unavailable. Check your KNMI EDR credentials in the environment.",
                file=sys.stderr,
            )
        except knmi_edr.KnmiProviderError:
            print(
                "KNMI catalogue unavailable. The provider request failed.",
                file=sys.stderr,
            )
    if args.provider in ("both", "wow"):
        try:
            snapshot = wow.fetch_snapshot()
            stations.extend(snapshot.stations)
            observations = snapshot.observations
            available.append("WOW snapshot")
        except wow.WowProviderError:
            print(
                "WOW snapshot unavailable. The provider request failed.",
                file=sys.stderr,
            )
    if not available:
        print("No requested station provider was available.", file=sys.stderr)
        return 1
    if args.provider == "both" and len(available) == 1:
        print("Partial provider availability.", file=sys.stderr)
    print(f"Available sources {', '.join(available)}")

    candidates = discover_stations(
        profile.coordinates,
        stations,
        observations,
        reference_time=_utc_now(),
        maximum_age=maximum_age,
        bucket_start_providers={wow.PROVIDER},
    )
    _print_selection(
        select_stations(
            candidates,
            policy,
            include=args.include,
            exclude=args.exclude,
            preferred_official_provider=knmi_edr.PROVIDER,
        ),
        verbose=args.verbose,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
