"""On-demand station catalogue and measurements from the KNMI EDR API."""

import json
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.client import HTTPException
from math import isfinite
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, build_opener

from habiwise import _credentials as credentials
from habiwise import time_integrity
from habiwise._provider_http import NoRedirects, retry_after, retry_after_value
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
    ProviderQualityFlag,
    StationClassification,
    StationIdentity,
    StationMetadata,
    WeatherObservation,
    WeatherStation,
    _parse_provider_timestamp,
    _validate_retrieval_time,
)

PROVIDER = "KNMI"
COLLECTION = "10-minute-in-situ-meteorological-observations"
DATASET_VERSION = "1.0"
HISTORY_START = datetime(2012, 1, 1, tzinfo=UTC)
HISTORY_STEP = timedelta(minutes=10)
HISTORY_WINDOW = timedelta(hours=12)
API_KEY_ENV = credentials.EDR_API_KEY_ENV
DEFAULT_HOURS = 2
MAX_HOURS = 24
DEFAULT_PARAMETERS = ("ta", "dd", "ff", "gff")

_ENDPOINT = f"https://api.dataplatform.knmi.nl/edr/v1/collections/{COLLECTION}"
_TIMEOUT = 10
_MAX_BYTES = 2 * 1024 * 1024
_COVERAGE_JSON = "application/vnd.coverage+json"
_INVALID = "KNMI returned an invalid or unsupported response."
_NERC = "https://vocab.nerc.ac.uk/standard_name/"
_CRS_AXES = {
    "http://www.opengis.net/def/crs/EPSG/0/4326": ["y", "x"],
    "http://www.opengis.net/def/crs/OGC/1.3/CRS84": ["x", "y"],
}
_AGGREGATIONS = {
    "instant": ObservationAggregation.INSTANT,
    "mean": ObservationAggregation.MEAN,
    "maximum": ObservationAggregation.MAXIMUM,
    "minimum": ObservationAggregation.MINIMUM,
    "sum": ObservationAggregation.SUM,
}

# Check the quantity and unit that the response declares before consuming values.
# In particular, pressure codes alone do not identify their reference level.
_QUANTITIES: dict[str, ObservedVariable] = {
    "air_temperature": WeatherVariable.TEMPERATURE,
    "relative_humidity": WeatherVariable.RELATIVE_HUMIDITY,
    "dew_point_temperature": WeatherVariable.DEW_POINT,
    "wind_from_direction": WeatherVariable.WIND_DIRECTION,
    "wind_speed": WeatherVariable.WIND_SPEED,
    "wind_speed_of_gust": WeatherVariable.WIND_GUST,
    "air_pressure": WeatherVariable.SURFACE_PRESSURE,
    "surface_air_pressure": WeatherVariable.SURFACE_PRESSURE,
    "air_pressure_at_mean_sea_level": WeatherVariable.PRESSURE_MSL,
    "lwe_precipitation_rate": ObservationVariable.PRECIPITATION_INTENSITY,
    "rainfall_rate": ObservationVariable.PRECIPITATION_INTENSITY,
    "precipitation_flux": ObservationVariable.PRECIPITATION_INTENSITY,
    "lwe_thickness_of_precipitation_amount": WeatherVariable.PRECIPITATION,
    "thickness_of_rainfall_amount": WeatherVariable.PRECIPITATION,
    "rainfall_amount": WeatherVariable.PRECIPITATION,
    "surface_downwelling_shortwave_flux_in_air": WeatherVariable.GLOBAL_IRRADIANCE,
}
_PARAMETER_VARIABLES: dict[str, tuple[ObservedVariable, ...]] = {
    "ta": (WeatherVariable.TEMPERATURE,),
    "rh": (WeatherVariable.RELATIVE_HUMIDITY,),
    "td": (WeatherVariable.DEW_POINT,),
    "dd": (WeatherVariable.WIND_DIRECTION,),
    "ff": (WeatherVariable.WIND_SPEED,),
    "gff": (WeatherVariable.WIND_GUST,),
    "p0": (WeatherVariable.SURFACE_PRESSURE, WeatherVariable.PRESSURE_MSL),
    "pp": (WeatherVariable.SURFACE_PRESSURE, WeatherVariable.PRESSURE_MSL),
    "rg": (ObservationVariable.PRECIPITATION_INTENSITY,),
    "R1H": (WeatherVariable.PRECIPITATION,),
    "qg": (WeatherVariable.GLOBAL_IRRADIANCE,),
}
SUPPORTED_PARAMETERS = tuple(_PARAMETER_VARIABLES)


class KnmiProviderError(ValueError):
    """KNMI EDR could not return a usable response."""

    def __init__(
        self,
        message: str,
        *,
        retry_notice: str = "",
        reason: str = "invalid-response",
        retry_delay: datetime | timedelta | None = None,
    ) -> None:
        super().__init__(message)
        self.retry_notice = retry_notice
        self.reason = reason
        self.retry_delay = retry_delay


class KnmiConfigurationError(ValueError):
    """A local KNMI EDR setting or argument is invalid."""


class KnmiCredentialError(KnmiConfigurationError):
    """The local EDR key is missing or malformed."""


_OPENER = build_opener(NoRedirects())


@dataclass(frozen=True, slots=True)
class StationCatalogue:
    """The normalized collection locations and their retrieval time."""

    retrieved_at: datetime
    stations: tuple[WeatherStation, ...]


@dataclass(frozen=True, slots=True)
class StationObservations:
    """Measurements and location metadata returned by a single KNMI request."""

    station: StationIdentity
    coordinates: Coordinates | None
    retrieved_at: datetime
    observations: tuple[WeatherObservation, ...]
    unavailable_parameters: tuple[str, ...]
    reported_times: int = 0
    reported: tuple[datetime, ...] = ()


@dataclass(frozen=True, slots=True)
class _Parameter:
    variable: ObservedVariable
    factor: float
    aggregation: ObservationAggregation
    duration: timedelta | None
    preceding: bool


def _utc_now() -> datetime:
    return time_integrity.now()


def configured_api_key() -> str:
    key = os.environ.get(API_KEY_ENV)
    if not key:
        raise KnmiCredentialError(f"Set the {API_KEY_ENV} environment variable.")
    if any(not 33 <= ord(char) <= 126 for char in key):
        raise KnmiCredentialError(f"{API_KEY_ENV} contains invalid characters.")
    return key


def _request(path: str, accept: str) -> tuple[dict[str, object], datetime]:
    key = configured_api_key()
    request = Request(
        f"{_ENDPOINT}{path}", headers={"Accept": accept, "Authorization": key}
    )
    # The last check before the network: every request of a multi-request
    # operation (a catalogue, then observations) decides again for itself. It
    # cannot be atomic with the packet leaving; the clock may still step between
    # this line and the socket.
    time_integrity.check_dispatch(Operation.ACQUIRE, "knmi-edr", transport=True)
    try:
        with _OPENER.open(request, timeout=_TIMEOUT) as response:
            time_integrity.note_response()  # a response arrived, whatever it holds
            partial = getattr(response, "status", 200) == 206
            headers = getattr(response, "headers", None)
            length = headers.get("Content-Length") if headers is not None else None
            if headers is not None and headers.get("Content-Range") is not None:
                partial = True
            body = response.read(_MAX_BYTES + 1)
    except HTTPError as error:
        time_integrity.note_response()  # an error status is still a response
        error.close()
        header = error.headers.get("Retry-After") if error.headers is not None else None
        retry = retry_after(header)
        reason = "http-error"
        if error.code == 429 or (error.code == 403 and retry):
            message = "KNMI's rate limit was reached." + retry
            reason = "rate-limited"
        elif error.code == 401:
            message = "KNMI rejected the API credentials."
            reason = "credentials-rejected"
        elif error.code == 403:
            message = "KNMI denied access. Check the API key and quota."
            reason = "access-denied"
        elif error.code == 404:
            message = (
                "KNMI could not find the requested resource (HTTP 404). "
                "Check the station ID and query window when requesting observations."
            )
        elif 300 <= error.code < 400:
            message = "KNMI returned an unexpected redirect."
        elif error.code == 400:
            message = "KNMI rejected the query. Check the station ID and parameters."
            reason = "invalid-scope"
        else:
            message = "KNMI EDR is unavailable." + (retry if error.code >= 500 else "")
            if 500 <= error.code < 600:
                reason = "server-error"
        notice = ""
        if error.code in (403, 429) or 500 <= error.code < 600:
            notice = retry or " Wait before retrying."
        raise KnmiProviderError(
            message.replace(key, "[redacted]"),
            retry_notice=notice.replace(key, "[redacted]"),
            reason=reason,
            retry_delay=retry_after_value(header),
        ) from None
    except TimeoutError:
        raise KnmiProviderError(
            "The KNMI EDR request timed out.", reason="timeout"
        ) from None
    except URLError as error:
        if isinstance(error.reason, TimeoutError):
            raise KnmiProviderError(
                "The KNMI EDR request timed out.", reason="timeout"
            ) from None
        raise KnmiProviderError(
            "KNMI EDR is unavailable.", reason="network-error"
        ) from None
    except (OSError, HTTPException, ValueError):
        raise KnmiProviderError(
            "KNMI EDR is unavailable.", reason="network-error"
        ) from None
    retrieved_at = _utc_now()
    try:
        if len(body) > _MAX_BYTES:
            raise KnmiProviderError("The KNMI response exceeded the size limit.")
        if partial or (length is not None and int(length) != len(body)):
            raise KnmiProviderError(_INVALID)
        return _object(json.loads(body)), retrieved_at
    except KnmiProviderError:
        raise
    except (ValueError, RecursionError):
        raise KnmiProviderError(_INVALID) from None


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError
    return value


def _array(value: object) -> list[object]:
    if not isinstance(value, list):
        raise ValueError
    return value


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError
    return value


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError
    if not isfinite(value):
        raise ValueError
    return float(value)


def _station(feature: object) -> WeatherStation:
    document = _object(feature)
    geometry = _object(document["geometry"])
    properties = _object(document["properties"])
    if document["type"] != "Feature" or geometry["type"] != "Point":
        raise ValueError
    longitude, latitude, *_ = _array(geometry["coordinates"])
    height = properties.get("height_above_mean_sea_level")
    return WeatherStation(
        identity=StationIdentity(PROVIDER, _text(document["id"])),
        display_name=_text(properties["name"]),
        coordinates=Coordinates.parse(latitude, longitude),
        classification=StationClassification.OFFICIAL,
        elevation_m=StationMetadata(MetadataOrigin.REPORTED, _number(height))
        if height is not None
        else StationMetadata(),
        supported_variables=_station_variables(properties.get("parameter-name")),
    )


def _station_variables(value: object) -> StationMetadata[frozenset[ObservedVariable]]:
    if value is None:
        return StationMetadata()
    names = [_text(name) for name in _array(value)]
    variables = frozenset(
        choices[0]
        for name in names
        if len(choices := _PARAMETER_VARIABLES.get(name, ())) == 1
    )
    if names and not variables:
        return StationMetadata()
    return StationMetadata(MetadataOrigin.REPORTED, variables)


def list_stations() -> tuple[WeatherStation, ...]:
    """Read the collection's GeoJSON station catalogue."""
    return fetch_station_catalogue().stations


def fetch_station_catalogue() -> StationCatalogue:
    """Read the catalogue with the UTC time at which it was received."""
    document, retrieved_at = _request("/locations", "application/geo+json")
    try:
        if document["type"] != "FeatureCollection":
            raise ValueError
        stations = tuple(_station(item) for item in _array(document["features"]))
        if len({station.identity for station in stations}) != len(stations):
            raise ValueError
        links = _array(document.get("links", []))
        has_next = any(_object(link).get("rel") == "next" for link in links)
        matched = document.get("numberMatched")
    except (KeyError, ValueError, OverflowError):
        raise KnmiProviderError(_INVALID) from None
    if has_next or (type(matched) is int and matched > len(stations)):
        raise KnmiProviderError(
            "KNMI returned a partial station catalogue. Page retrieval is unsupported."
        )
    return StationCatalogue(retrieved_at, stations)


def _utc_string(value: datetime) -> str:
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def _measurement_type(
    document: dict[str, object],
) -> tuple[ObservationAggregation, timedelta | None, bool]:
    measurement = document.get("measurementType")
    if measurement is None:
        return ObservationAggregation.UNKNOWN, None, False
    metadata = _object(measurement)
    method = _text(metadata["method"])
    aggregation = _AGGREGATIONS.get(method, ObservationAggregation.UNKNOWN)
    duration = metadata.get("duration")
    if duration is None:
        return aggregation, None, False
    match = re.fullmatch(
        r"(-)?PT(?:(\d{1,2})H)?(?:(\d{1,2})M)?(?:(\d{1,2})S)?",
        _text(duration),
    )
    if match is None or all(part is None for part in match.groups()[1:]):
        return aggregation, None, False
    sign, hours, minutes, seconds = match.groups()
    interval = timedelta(
        hours=int(hours or 0), minutes=int(minutes or 0), seconds=int(seconds or 0)
    )
    return aggregation, interval or None, sign == "-"


def _parameter(name: str, value: object) -> _Parameter:
    document = _object(value)
    if document["type"] != "Parameter":
        raise ValueError
    observed = _object(document["observedProperty"])
    identifier = _text(observed["id"])
    if identifier.startswith(_NERC):
        standard_name = identifier.removeprefix(_NERC).rstrip("/")
        if document.get("eumetnet:standard_name", standard_name) != standard_name:
            raise ValueError
    else:
        standard_name = _text(document["eumetnet:standard_name"])
    variable = _QUANTITIES[standard_name]
    if variable not in _PARAMETER_VARIABLES[name]:
        raise ValueError
    symbol = _object(_object(document["unit"])["symbol"])
    unit = _text(symbol["value"])
    if (unit, variable.unit) == ("m/s", "km/h"):
        factor = 3.6
    elif (unit, variable.unit) == ("W/m^2", "W/m²") or unit == variable.unit:
        factor = 1.0
    else:
        raise ValueError
    aggregation, duration, preceding = _measurement_type(document)
    if variable is WeatherVariable.PRECIPITATION and (
        aggregation is not ObservationAggregation.SUM
        or duration != timedelta(hours=1)
        or not preceding
    ):
        raise ValueError
    return _Parameter(variable, factor, aggregation, duration, preceding)


def _coordinates(referencing: object, axes: dict[str, object]) -> Coordinates:
    (longitude,) = _array(_object(axes["x"])["values"])
    (latitude,) = _array(_object(axes["y"])["values"])
    spatial = temporal = False
    for value in _array(referencing):
        reference = _object(value)
        names = _array(reference["coordinates"])
        system = _object(reference["system"])
        if system["type"] == "GeographicCRS":
            identifier = _text(system["id"]).replace("https://", "http://", 1)
            if spatial or names != _CRS_AXES[identifier]:
                raise ValueError
            spatial = True
        elif system["type"] == "TemporalRS":
            if temporal or names != ["t"] or system["calendar"] != "Gregorian":
                raise ValueError
            temporal = True
    if not (spatial and temporal):
        raise ValueError
    return Coordinates.parse(latitude, longitude)


def _range(value: object, count: int, *, quality: bool = False) -> list[object]:
    document = _object(value)
    names = _array(document["axisNames"])
    shape = _array(document["shape"])
    if (
        document["type"] != "NdArray"
        or (
            document["dataType"] not in ("float", "integer")
            and not (quality and document["dataType"] == "string")
        )
        or "t" not in names
        or len(set(names)) != len(names)
        or set(names) - {"t", "y", "x"}
        or any(type(size) is not int for size in shape)
        or shape != [count if name == "t" else 1 for name in names]
    ):
        raise ValueError
    values = _array(document["values"])
    if len(values) != count:
        raise ValueError
    return values


def _quality_range(
    name: str,
    value: object,
    definition: object,
    groups: object,
    count: int,
) -> tuple[ProviderQualityFlag, ...]:
    # The MetOcean EDR profile can group a measurement and its ancillary data.
    # Require both the association and an explicit quality quantity.
    base = name.removesuffix("_q")
    if not any(
        base in members and name in members
        for group in _array(groups)
        if (members := _array(_object(group)["members"]))
    ):
        raise ValueError
    metadata = _object(definition)
    observed = _object(metadata["observedProperty"])
    identifier = _text(observed["id"])
    if (
        metadata["type"] != "Parameter"
        or identifier.rstrip("/").rsplit("/", 1)[-1] != "quality_flag"
    ):
        raise ValueError
    result: list[ProviderQualityFlag] = []
    for item in _range(value, count, quality=True):
        if item is None or isinstance(item, str):
            result.append(item)
        elif type(item) is int:
            result.append(item)
        else:
            result.append(_number(item))
    return tuple(result)


def _observation(
    station: StationIdentity,
    definition: _Parameter,
    value: object,
    valid_at: datetime,
    retrieved_at: datetime,
    flag: tuple[tuple[str, ProviderQualityFlag], ...],
) -> WeatherObservation:
    interval = None
    if definition.duration is not None:
        interval = MeasurementInterval(
            start=valid_at - definition.duration if definition.preceding else None,
            end=valid_at if definition.preceding else None,
            duration=definition.duration,
        )
    return WeatherObservation(
        station=station,
        variable=definition.variable,
        value=None if value is None else _number(value) * definition.factor,
        valid_at=valid_at,
        retrieved_at=retrieved_at,
        aggregation=definition.aggregation,
        interval=interval,
        quality=ObservationQuality.MISSING
        if value is None
        else ObservationQuality.UNKNOWN,
        provider_quality_flags=flag,
    )


def _series(
    document: dict[str, object],
    coverage: dict[str, object],
    station: StationIdentity,
    parameters: tuple[str, ...],
    start: datetime,
    end: datetime,
    retrieved_at: datetime,
    *,
    historical: bool = False,
) -> StationObservations:
    domain = _object(coverage["domain"])
    if (
        coverage["type"] != "Coverage"
        or coverage["eumetnet:locationId"] != station.station_id
        or domain["type"] != "Domain"
        or domain["domainType"] != "PointSeries"
    ):
        raise ValueError
    axes = _object(domain["axes"])
    if set(axes) != {"t", "x", "y"}:
        raise ValueError
    coordinates = _coordinates(
        domain.get("referencing", document.get("referencing")), axes
    )
    times = [
        _parse_provider_timestamp(value)
        for value in _array(_object(axes["t"])["values"])
    ]
    if not times or len(times) != len(set(times)):
        raise ValueError
    latest = max(times)
    if min(times) < start or latest > end:
        raise ValueError
    if historical and any((instant - start) % HISTORY_STEP for instant in times):
        raise ValueError
    _validate_retrieval_time(latest, retrieved_at)
    definitions = _object(coverage.get("parameters", document.get("parameters", {})))
    ranges = _object(coverage["ranges"])
    companions = {f"{name}_q": name for name in parameters if name in ranges}
    extra = set(ranges) - set(parameters)
    if extra - companions.keys():
        raise ValueError
    groups = coverage.get("parameterGroups", document.get("parameterGroups", []))
    flags = {
        companions[name]: (
            name,
            _quality_range(name, ranges[name], definitions[name], groups, len(times)),
        )
        for name in extra
    }
    unavailable = tuple(name for name in parameters if name not in ranges)
    series = []
    variables: set[ObservedVariable] = set()
    for name in parameters:
        if name in ranges:
            definition = _parameter(name, definitions[name])
            if definition.variable in variables:
                raise ValueError
            variables.add(definition.variable)
            series.append((name, definition, _range(ranges[name], len(times))))
    observations = tuple(
        _observation(
            station,
            definition,
            values[index],
            times[index],
            retrieved_at,
            ((flags[name][0], flags[name][1][index]),) if name in flags else (),
        )
        for index in sorted(range(len(times)), key=times.__getitem__)
        for name, definition, values in series
    )
    return StationObservations(
        station,
        coordinates,
        retrieved_at,
        observations,
        unavailable,
        len(times),
        tuple(sorted(times)),
    )


def fetch_observations(
    station_id: str,
    *,
    hours: int = DEFAULT_HOURS,
    parameters: Sequence[str] = DEFAULT_PARAMETERS,
    require_complete: bool = False,
) -> StationObservations:
    """Read a bounded UTC series for one explicitly selected EDR location ID."""
    if type(hours) is not int or not 1 <= hours <= MAX_HOURS:
        raise KnmiConfigurationError(f"Choose between 1 and {MAX_HOURS} hours.")
    names = validate_selection(station_id, parameters)
    end = _utc_now().replace(microsecond=0)
    start = end - timedelta(hours=hours)
    return _fetch_series(
        station_id, names, start, end, require_complete=require_complete
    )


def validate_selection(station_id: str, parameters: Sequence[str]) -> tuple[str, ...]:
    """Check request selection without using the network.

    The configured KNMI keys are read only to refuse a station ID that contains one.
    """
    if isinstance(station_id, str) and credentials.contains_secret((station_id,)):
        raise KnmiConfigurationError(credentials.EMBEDDED_KEY_DIAGNOSTIC)
    if (
        not isinstance(station_id, str)
        or not station_id.strip()
        or station_id in (".", "..")
        or any(char in station_id for char in ",/\\")
        or not station_id.isprintable()
    ):
        raise KnmiConfigurationError("Provide one valid KNMI EDR location ID.")
    names = tuple(parameters)
    if (
        not names
        or any(name not in _PARAMETER_VARIABLES for name in names)
        or len(set(names)) != len(names)
    ):
        raise KnmiConfigurationError("Choose distinct supported KNMI parameter IDs.")
    return names


def historical_period(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    """Normalize and validate a historical [start, end) scope."""
    diagnostic = (
        "Use a past KNMI range from 2012 onward with UTC bounds on ten-minute ticks."
    )
    if start.utcoffset() is None or end.utcoffset() is None:
        raise KnmiConfigurationError(diagnostic)
    try:
        start, end = start.astimezone(UTC), end.astimezone(UTC)
    except OverflowError:
        raise KnmiConfigurationError(diagnostic) from None
    if (
        not HISTORY_START <= start < end <= _utc_now()
        or (start - HISTORY_START) % HISTORY_STEP
        or (end - HISTORY_START) % HISTORY_STEP
    ):
        raise KnmiConfigurationError(diagnostic)
    return start, end


def fetch_history(
    station_id: str, start: datetime, end: datetime, *, parameters: Sequence[str]
) -> StationObservations:
    """Read one historical chunk of up to 12 hours on the reporting grid."""
    names = validate_selection(station_id, parameters)
    start, end = historical_period(start, end)
    if end - start > HISTORY_WINDOW:
        raise KnmiConfigurationError("Choose at most 12 hours per historical request.")
    return _fetch_series(station_id, names, start, end - HISTORY_STEP, historical=True)


def fetch_ticks(
    station_id: str, first: datetime, last: datetime, *, parameters: Sequence[str]
) -> StationObservations:
    """Read a closed range of published reporting ticks in one location query.

    Unlike a historical [start, end) chunk, the newest tick may be the latest
    validity, whose exclusive end would still lie in the future.
    """
    names = validate_selection(station_id, parameters)
    diagnostic = "Use published KNMI reporting ticks within one 12-hour request."
    if first.utcoffset() is None or last.utcoffset() is None:
        raise KnmiConfigurationError(diagnostic)
    try:
        first, last = first.astimezone(UTC), last.astimezone(UTC)
    except OverflowError:
        raise KnmiConfigurationError(diagnostic) from None
    if (
        not HISTORY_START <= first <= last <= _utc_now()
        or last - first >= HISTORY_WINDOW
        or (first - HISTORY_START) % HISTORY_STEP
        or (last - HISTORY_START) % HISTORY_STEP
    ):
        raise KnmiConfigurationError(diagnostic)
    return _fetch_series(station_id, names, first, last, historical=True)


def _check_complete_coverage(document: dict[str, object], count: int) -> None:
    if any(
        _object(link).get("rel") == "next" for link in _array(document.get("links", []))
    ):
        raise ValueError
    for field in ("numberMatched", "numberReturned"):
        if field in document and (
            type(document[field]) is not int or document[field] != count
        ):
            raise ValueError
    if (
        document.get("partial", False) is not False
        or document.get("truncated", False) is not False
    ):
        raise ValueError


def _fetch_series(
    station_id: str,
    names: tuple[str, ...],
    start: datetime,
    end: datetime,
    *,
    historical: bool = False,
    require_complete: bool = False,
) -> StationObservations:
    requested_time = f"{_utc_string(start)}/{_utc_string(end)}"
    if historical and start == end:
        requested_time = _utc_string(start)
    query = urlencode(
        {
            "datetime": requested_time,
            "parameter-name": ",".join(names),
        }
    )
    document, retrieved_at = _request(
        f"/locations/{quote(station_id, safe='')}?{query}",
        _COVERAGE_JSON,
    )
    station = StationIdentity(PROVIDER, station_id)
    try:
        if document["type"] != "CoverageCollection" or document.get(
            "domainType"
        ) not in (None, "PointSeries"):
            raise ValueError
        coverages = _array(document["coverages"])
        if historical or require_complete:
            _check_complete_coverage(document, len(coverages))
        if coverages:
            (item,) = coverages
            coverage = _object(item)
            if historical or require_complete:
                _check_complete_coverage(coverage, 1)
            return _series(
                document,
                coverage,
                station,
                names,
                start,
                end,
                retrieved_at,
                historical=historical,
            )
    except (KeyError, ValueError, TypeError, OverflowError):
        raise KnmiProviderError(_INVALID) from None
    return StationObservations(station, None, retrieved_at, (), names)
