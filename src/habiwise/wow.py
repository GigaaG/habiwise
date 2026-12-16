"""One recent station snapshot from the WOW map endpoint."""

import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from http.client import HTTPException
from math import isfinite
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from habiwise import time_integrity
from habiwise._provider_http import NoRedirects, retry_after
from habiwise.home import Coordinates
from habiwise.time_integrity import Operation
from habiwise.weather import WeatherVariable
from habiwise.weather_observations import (
    MeasurementInterval,
    MetadataOrigin,
    ObservationAggregation,
    ObservationQuality,
    ObservationVariable,
    ObservedVariable,
    StationClassification,
    StationIdentity,
    StationMetadata,
    WeatherObservation,
    WeatherStation,
    _parse_provider_timestamp,
    _validate_retrieval_time,
)

PROVIDER = "WOW"
ENDPOINT = "https://wow.meteo.be/api/v2/observation"

_TIMEOUT = 10
_MAX_BYTES = 8 * 1024 * 1024
_BUCKET_LENGTH = timedelta(minutes=5)
_OPENER = build_opener(NoRedirects())
_INVALID = "WOW returned an invalid or unsupported GeoJSON snapshot."

# The controller publishes values after the upstream aggregation and unit conversions.
_FIELDS: dict[str, ObservedVariable] = {
    "dt": WeatherVariable.TEMPERATURE,
    "dpt": WeatherVariable.DEW_POINT,
    "dws": WeatherVariable.WIND_SPEED,
    "dwd": WeatherVariable.WIND_DIRECTION,
    "drr": ObservationVariable.PRECIPITATION_INTENSITY,
    "dra": ObservationVariable.CUMULATIVE_PRECIPITATION,
    "dm": WeatherVariable.PRESSURE_MSL,
    "dh": WeatherVariable.RELATIVE_HUMIDITY,
    "dsr": ObservationVariable.SOLAR_IRRADIANCE,
}
SUPPORTED_VARIABLES = tuple(_FIELDS.values())


class WowProviderError(ValueError):
    """WOW could not return a usable snapshot envelope."""


@dataclass(frozen=True, slots=True)
class WowSnapshot:
    """One retrieved snapshot with normalized records and parsing counts."""

    retrieved_at: datetime
    stations: tuple[WeatherStation, ...]
    observations: tuple[WeatherObservation, ...]
    received_features: int
    invalid_features: int
    duplicate_features: int
    unusable_measurement_records: int
    missing_values: int
    invalid_values: int
    unsupported_values: int


def _request() -> tuple[object, datetime]:
    request = Request(
        ENDPOINT, headers={"Accept": "application/geo+json, application/json"}
    )
    # The last check before the network. It cannot be atomic with the request.
    time_integrity.check_dispatch(Operation.ACQUIRE, "wow", transport=True)
    try:
        with _OPENER.open(request, timeout=_TIMEOUT) as response:
            time_integrity.note_response()  # a response arrived, whatever it holds
            body = response.read(_MAX_BYTES + 1)
    except HTTPError as error:
        time_integrity.note_response()  # an error status is still a response
        error.close()
        if error.code == 429:
            message = "WOW's rate limit was reached." + retry_after(
                error.headers.get("Retry-After") if error.headers is not None else None
            )
        elif 300 <= error.code < 400:
            message = "WOW returned an unexpected redirect."
        else:
            message = f"WOW returned HTTP {error.code}."
        raise WowProviderError(message) from None
    except TimeoutError:
        raise WowProviderError("The WOW request timed out.") from None
    except URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise WowProviderError("The WOW request timed out.") from None
        raise WowProviderError("WOW is unavailable.") from None
    except (OSError, HTTPException, ValueError):
        raise WowProviderError("WOW is unavailable.") from None
    retrieved_at = time_integrity.now()
    if len(body) > _MAX_BYTES:
        raise WowProviderError("The WOW response exceeded the size limit.")
    try:
        return json.loads(body), retrieved_at
    except (ValueError, RecursionError):
        raise WowProviderError(_INVALID) from None


def _number(value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not isfinite(value)
    ):
        raise ValueError
    return float(value)


def _feature_parts(
    feature: object,
) -> tuple[StationIdentity, dict[str, object], object]:
    if not isinstance(feature, dict) or feature.get("type") != "Feature":
        raise ValueError
    properties = feature.get("properties")
    if not isinstance(properties, dict):
        raise ValueError
    station_id = properties.get("site_id")
    if not isinstance(station_id, str) or station_id != feature.get("id"):
        raise ValueError
    return StationIdentity(PROVIDER, station_id), properties, feature.get("geometry")


def _station(
    identity: StationIdentity, properties: dict[str, object], geometry: object
) -> WeatherStation:
    if not isinstance(geometry, dict) or geometry.get("type") != "Point":
        raise ValueError
    position = geometry.get("coordinates")
    name = properties.get("name")
    if not isinstance(position, list) or len(position) not in (2, 3):
        raise ValueError
    if not isinstance(name, str):
        raise ValueError
    coordinates = Coordinates.parse(position[1], position[0])
    elevation = (
        StationMetadata(MetadataOrigin.REPORTED, _number(position[2]))
        if len(position) == 3
        else StationMetadata[float](MetadataOrigin.ABSENT)
    )
    official = properties.get("isOfficial")
    classification = StationClassification.UNKNOWN
    if official is True:
        classification = StationClassification.OFFICIAL
    elif official is False:
        classification = StationClassification.COMMUNITY
    return WeatherStation(identity, name, coordinates, classification, elevation)


def fetch_snapshot() -> WowSnapshot:
    """Fetch once and isolate invalid or unsupported data within the snapshot."""
    document, retrieved_at = _request()
    if (
        not isinstance(document, dict)
        or document.get("type") != "FeatureCollection"
        or not isinstance(features := document.get("features"), list)
        or "crs" in document
    ):
        raise WowProviderError(_INVALID)

    identified: list[tuple[StationIdentity, dict[str, object], object]] = []
    invalid_features = 0
    for feature in features:
        try:
            parts = _feature_parts(feature)
        except ValueError:
            invalid_features += 1
            continue
        identified.append(parts)

    identity_counts = Counter(identity for identity, _, _ in identified)
    stations: list[WeatherStation] = []
    observations: list[WeatherObservation] = []
    duplicate_features = unusable_records = missing_values = invalid_values = (
        unsupported_values
    ) = 0
    for identity, properties, geometry in identified:
        if identity_counts[identity] > 1:
            duplicate_features += 1
            continue
        try:
            station = _station(identity, properties, geometry)
        except (ValueError, OverflowError):
            invalid_features += 1
            continue
        stations.append(station)

        primary = properties.get("primary")
        try:
            start = _parse_provider_timestamp(properties.get("timestamp"))
            _validate_retrieval_time(start, retrieved_at)
            end = start + _BUCKET_LENGTH
        except (ValueError, OverflowError):
            unusable_records += 1
            continue
        if not isinstance(primary, dict):
            unusable_records += 1
            continue

        unsupported_values += len(primary.keys() - _FIELDS.keys())
        bucket = MeasurementInterval(start=start, end=end, duration=_BUCKET_LENGTH)
        for field, variable in _FIELDS.items():
            raw = primary.get(field)
            value = None
            if raw is None:
                missing_values += 1
            else:
                try:
                    value = _number(raw)
                except (ValueError, OverflowError):
                    invalid_values += 1
                    continue
            cumulative = variable is ObservationVariable.CUMULATIVE_PRECIPITATION
            observations.append(
                WeatherObservation(
                    station=identity,
                    variable=variable,
                    value=value,
                    valid_at=start,
                    retrieved_at=retrieved_at,
                    interval=None if cumulative else bucket,
                    aggregation=(
                        ObservationAggregation.CUMULATIVE
                        if cumulative
                        else ObservationAggregation.MEAN
                    ),
                    quality=ObservationQuality.MISSING
                    if value is None
                    else ObservationQuality.UNKNOWN,
                )
            )

    return WowSnapshot(
        retrieved_at=retrieved_at,
        stations=tuple(stations),
        observations=tuple(observations),
        received_features=len(features),
        invalid_features=invalid_features,
        duplicate_features=duplicate_features,
        unusable_measurement_records=unusable_records,
        missing_values=missing_values,
        invalid_values=invalid_values,
        unsupported_values=unsupported_values,
    )
