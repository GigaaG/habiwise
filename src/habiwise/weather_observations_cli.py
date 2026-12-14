"""Inspect KNMI station measurements on demand."""

import argparse
import os
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta

from habiwise import knmi_edr
from habiwise.weather_observations import WeatherStation

_STALE_AFTER = timedelta(minutes=30)
_SOURCE = f"Source {knmi_edr.PROVIDER} EDR / {knmi_edr.COLLECTION}"


def _utc(instant: datetime) -> str:
    return instant.isoformat().replace("+00:00", "Z")


def _safe(value: str) -> str:
    key = os.environ.get(knmi_edr.API_KEY_ENV)
    if key:
        value = value.replace(key, "[redacted]")
    return "".join(char if char.isprintable() else repr(char)[1:-1] for char in value)


def _station_line(station: WeatherStation) -> str:
    position = f"{station.coordinates.latitude:g}, {station.coordinates.longitude:g}"
    metadata = [
        f"{station.identity.station_id}  {station.display_name}",
        position,
        station.classification.value,
    ]
    if station.elevation_m.value is not None:
        metadata.append(f"{station.elevation_m.value:g} m elevation")
    if station.supported_variables.value is not None:
        labels = sorted(item.value[0] for item in station.supported_variables.value)
        metadata.append(", ".join(labels) if labels else "no reported measurements")
    return "  |  ".join(metadata)


def _print_observations(result: knmi_edr.StationObservations) -> None:
    print(f"Station {_safe(result.station.station_id)}")
    if result.coordinates is not None:
        print(
            f"Coordinates {result.coordinates.latitude:g}, {result.coordinates.longitude:g}"
        )
    print(f"Retrieved {_utc(result.retrieved_at)}")
    available = [
        item.valid_at for item in result.observations if item.value is not None
    ]
    if available:
        latest = max(available)
        freshness = " (stale)" if result.retrieved_at - latest > _STALE_AFTER else ""
        print(f"Latest available measurement {_utc(latest)}{freshness}")
    else:
        print("No measurement values available in the requested window.")
    for item in result.observations:
        value = "missing" if item.value is None else f"{item.value:g}"
        labels = [str(item.aggregation)]
        if item.interval is not None and item.interval.duration is not None:
            labels.append(f"{item.interval.duration.total_seconds():g} s")
        labels.append(f"quality {item.quality}")
        labels.extend(
            _safe(f"{name}={flag!r}") for name, flag in item.provider_quality_flags
        )
        print(
            f"{_utc(item.valid_at)}  {item.variable.value[0]}  {value} {item.unit}  ({', '.join(labels)})"
        )
    if result.unavailable_parameters:
        print(f"Parameters omitted by KNMI {', '.join(result.unavailable_parameters)}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--list-stations", action="store_true", help="show the station catalogue"
    )
    mode.add_argument(
        "--station", metavar="LOCATION_ID", help="use the exact ID from the catalogue"
    )
    parser.add_argument(
        "--hours",
        type=int,
        help=f"recent window (default {knmi_edr.DEFAULT_HOURS}, maximum {knmi_edr.MAX_HOURS} hours)",
    )
    parser.add_argument(
        "--parameters",
        help=f"comma-separated IDs from {', '.join(knmi_edr.SUPPORTED_PARAMETERS)} (default {','.join(knmi_edr.DEFAULT_PARAMETERS)})",
    )
    args = parser.parse_args(argv)
    if args.list_stations and (args.hours is not None or args.parameters is not None):
        parser.error("--hours and --parameters require --station")
    try:
        if args.list_stations:
            stations = knmi_edr.list_stations()
            print(_SOURCE)
            for station in stations:
                print(_safe(_station_line(station)))
        else:
            hours = args.hours if args.hours is not None else knmi_edr.DEFAULT_HOURS
            parameters = (
                tuple(name.strip() for name in args.parameters.split(","))
                if args.parameters is not None
                else knmi_edr.DEFAULT_PARAMETERS
            )
            result = knmi_edr.fetch_observations(
                args.station, hours=hours, parameters=parameters
            )
            print(_SOURCE)
            _print_observations(result)
    except knmi_edr.KnmiConfigurationError as error:
        print(_safe(str(error)), file=sys.stderr)
        return 2
    except knmi_edr.KnmiProviderError as error:
        print(_safe(str(error)), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
