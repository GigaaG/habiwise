"""Discover and select observation stations using local coordinates."""

from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from math import asin, atan2, cos, degrees, isfinite, radians, remainder, sin, sqrt

from habiwise.home import Coordinates
from habiwise.weather_observations import (
    ObservationQuality,
    ObservedVariable,
    StationClassification,
    StationIdentity,
    WeatherObservation,
    WeatherStation,
    _as_utc,
)

_EARTH_RADIUS_KM = 6371.0088


class Sector(StrEnum):
    N = "N"
    NE = "NE"
    E = "E"
    SE = "SE"
    S = "S"
    SW = "SW"
    W = "W"
    NW = "NW"


_SECTORS = tuple(Sector)
_SECTOR_BOUNDARIES = tuple(22.5 + 45 * index for index in range(len(_SECTORS)))


@dataclass(frozen=True, slots=True)
class GeographicPosition:
    distance_km: float
    bearing_degrees: float | None = None
    sector: Sector | None = None


def sector_for(bearing_degrees: float) -> Sector:
    """Divide the compass into eight sectors centered on their named bearings."""
    return _SECTORS[
        bisect_right(_SECTOR_BOUNDARIES, bearing_degrees % 360) % len(_SECTORS)
    ]


def geographic_position(home: Coordinates, station: Coordinates) -> GeographicPosition:
    """Calculate spherical distance and initial true bearing from home."""
    lat1, lat2 = radians(home.latitude), radians(station.latitude)
    longitude_delta = remainder(station.longitude - home.longitude, 360)
    if home.latitude == station.latitude and (
        longitude_delta == 0 or abs(home.latitude) == 90
    ):
        return GeographicPosition(0)
    if home.latitude == -station.latitude and (
        abs(longitude_delta) == 180 or abs(home.latitude) == 90
    ):
        return GeographicPosition(_EARTH_RADIUS_KM * radians(180))

    delta_lon = radians(longitude_delta)
    haversine = (
        sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin(delta_lon / 2) ** 2
    )
    distance = 2 * _EARTH_RADIUS_KM * asin(sqrt(min(1, haversine)))
    bearing = (
        degrees(
            atan2(
                sin(delta_lon) * cos(lat2),
                cos(lat1) * sin(lat2) - sin(lat1) * cos(lat2) * cos(delta_lon),
            )
        )
        % 360
    )
    # True north at an exact pole depends on the choice of meridian.
    if abs(home.latitude) == 90:
        return GeographicPosition(distance)
    bearing = 0.0 if bearing == 360 else bearing
    return GeographicPosition(distance, bearing, sector_for(bearing))


class MeasurementStatus(StrEnum):
    UNKNOWN = "unknown"
    FRESH = "fresh"
    STALE = "stale"
    MISSING = "missing"
    INVALID = "invalid"
    FUTURE = "future"


class TimestampBasis(StrEnum):
    REPORTED = "reported time"
    INTERVAL_END = "interval end"
    BUCKET_START = "bucket start"


@dataclass(frozen=True, slots=True)
class VariableAvailability:
    variable: ObservedVariable
    status: MeasurementStatus
    source_timestamp: datetime | None = None
    timestamp_basis: TimestampBasis | None = None
    recent_numeric_timestamp: datetime | None = None


@dataclass(frozen=True, slots=True)
class StationCandidate:
    station: WeatherStation
    geography: GeographicPosition
    variables: tuple[VariableAvailability, ...]

    @property
    def recent_variables(self) -> frozenset[ObservedVariable]:
        return frozenset(
            item.variable
            for item in self.variables
            if item.recent_numeric_timestamp is not None
        )


@dataclass(frozen=True, slots=True)
class SelectionPolicy:
    initial_radius_km: float = 15
    maximum_radius_km: float = 50
    desired_minimum: int = 6
    target_maximum: int = 12

    def __post_init__(self) -> None:
        if not (
            isfinite(self.initial_radius_km)
            and isfinite(self.maximum_radius_km)
            and 0 < self.initial_radius_km <= self.maximum_radius_km
        ):
            raise ValueError(
                "Search radii must be finite and satisfy 0 < initial <= maximum."
            )
        if not 1 <= self.desired_minimum <= self.target_maximum:
            raise ValueError(
                "Station counts must satisfy 1 <= desired minimum <= target maximum."
            )


DEFAULT_MAXIMUM_AGE = timedelta(minutes=30)


def discover_stations(
    home: Coordinates,
    stations: Iterable[WeatherStation],
    observations: Iterable[WeatherObservation] = (),
    *,
    reference_time: datetime,
    maximum_age: timedelta = DEFAULT_MAXIMUM_AGE,
    bucket_start_providers: Collection[str] = (),
) -> tuple[StationCandidate, ...]:
    """Describe stations without network calls, distance limits or selection policy."""
    reference_time = _as_utc(reference_time, "reference_time")
    if maximum_age <= timedelta(0):
        raise ValueError("Maximum observation age must be positive.")
    home = Coordinates.parse(home.latitude, home.longitude)
    catalogue: dict[StationIdentity, WeatherStation] = {}
    for station in stations:
        if station.identity in catalogue:
            raise ValueError("Duplicate provider-scoped station identity.")
        catalogue[station.identity] = station

    grouped: defaultdict[
        StationIdentity, defaultdict[ObservedVariable, list[WeatherObservation]]
    ] = defaultdict(lambda: defaultdict(list))
    for observation in observations:
        if observation.station in catalogue:
            grouped[observation.station][observation.variable].append(observation)

    candidates = []
    for identity, station in catalogue.items():
        by_variable = grouped[identity]
        variables = by_variable.keys() | (
            station.supported_variables.value or frozenset()
        )
        candidates.append(
            StationCandidate(
                station,
                geographic_position(home, station.coordinates),
                tuple(
                    _assess(
                        variable,
                        by_variable[variable],
                        reference_time,
                        maximum_age,
                        identity.provider in bucket_start_providers,
                    )
                    for variable in sorted(
                        variables, key=lambda variable: variable.name
                    )
                ),
            )
        )
    return tuple(sorted(candidates, key=_distance_order))


def _assess(
    variable: ObservedVariable,
    readings: Sequence[WeatherObservation],
    reference_time: datetime,
    maximum_age: timedelta,
    bucket_start: bool,
) -> VariableAvailability:
    if not readings:
        return VariableAvailability(variable, MeasurementStatus.UNKNOWN)

    def numeric(reading: WeatherObservation) -> bool:
        return (
            reading.value is not None
            and reading.quality is not ObservationQuality.INVALID
        )

    def basis(reading: WeatherObservation) -> TimestampBasis:
        if bucket_start:
            return TimestampBasis.BUCKET_START
        if reading.interval is not None and reading.interval.end == reading.valid_at:
            return TimestampBasis.INTERVAL_END
        return TimestampBasis.REPORTED

    latest = max(
        readings,
        key=lambda item: (
            item.valid_at,
            item.retrieved_at is not None,
            item.retrieved_at or item.valid_at,
            numeric(item),
            item.quality.value,
            basis(item),
        ),
    )
    recent = max(
        (
            item.valid_at
            for item in readings
            if numeric(item)
            and timedelta(0) <= reference_time - item.valid_at <= maximum_age
        ),
        default=None,
    )
    age = reference_time - latest.valid_at
    if latest.quality is ObservationQuality.INVALID:
        status = MeasurementStatus.INVALID
    elif latest.value is None:
        status = MeasurementStatus.MISSING
    elif age < timedelta(0):
        status = MeasurementStatus.FUTURE
    elif age > maximum_age:
        status = MeasurementStatus.STALE
    else:
        status = MeasurementStatus.FRESH
    return VariableAvailability(
        variable, status, latest.valid_at, basis(latest), recent
    )


@dataclass(frozen=True, slots=True)
class StationDecision:
    candidate: StationCandidate
    reason: str


@dataclass(frozen=True, slots=True)
class StationSelection:
    selected: tuple[StationCandidate, ...]
    decisions: tuple[StationDecision, ...]
    effective_radius_km: float
    uncovered_sectors: tuple[Sector, ...]
    shortfall: int
    unknown_preferences: tuple[StationIdentity, ...]

    @property
    def recent_uncovered_sectors(self) -> tuple[Sector, ...]:
        covered = {
            item.geography.sector for item in self.selected if item.recent_variables
        }
        return tuple(sector for sector in Sector if sector not in covered)


def _identity_order(identity: StationIdentity) -> tuple[str, str]:
    return identity.provider, identity.station_id


def _distance_order(candidate: StationCandidate) -> tuple[float, str, str]:
    return candidate.geography.distance_km, *_identity_order(candidate.station.identity)


def _coverage_order(candidate: StationCandidate) -> tuple[bool, float, bool, str, str]:
    recent = bool(candidate.recent_variables)
    known_without_recent = not recent and any(
        item.status != MeasurementStatus.UNKNOWN for item in candidate.variables
    )
    distance, provider, station_id = _distance_order(candidate)
    return known_without_recent, distance, not recent, provider, station_id


def _fill_local_sector_gaps(
    automatic: list[StationCandidate],
    local: list[StationCandidate],
    manual: list[StationCandidate],
    reference: StationCandidate | None,
) -> set[StationIdentity]:
    covered = Counter(item.geography.sector for item in manual + automatic)
    added: set[StationIdentity] = set()
    for candidate in sorted(local, key=_coverage_order):
        sector = candidate.geography.sector
        if sector is None or covered[sector]:
            continue
        # Keep the closest pick and the official reference. Replace the farthest
        # pick whose removal leaves every already represented sector covered.
        for index in range(len(automatic) - 1, 0, -1):
            incumbent = automatic[index]
            previous_sector = incumbent.geography.sector
            if incumbent is reference or (
                previous_sector is not None and covered[previous_sector] == 1
            ):
                continue
            automatic[index] = candidate
            covered[previous_sector] -= 1
            covered[sector] += 1
            added.add(candidate.station.identity)
            break
        else:
            break
    if added:
        automatic.sort(key=_distance_order)
    return added


def select_stations(
    candidates: Iterable[StationCandidate],
    policy: SelectionPolicy = SelectionPolicy(),
    *,
    include: Collection[StationIdentity] = (),
    exclude: Collection[StationIdentity] = (),
    preferred_official_provider: str | None = None,
) -> StationSelection:
    """Select a sector-spanning network and explain each candidate's disposition."""
    ordered = sorted(candidates, key=_distance_order)
    identities = {candidate.station.identity for candidate in ordered}
    preferred_available = any(
        item.station.classification == StationClassification.OFFICIAL
        and item.station.identity.provider == preferred_official_provider
        for item in ordered
    )
    eligible = []
    manual = []
    reasons: dict[StationIdentity, str] = {}
    for item in ordered:
        station = item.station
        identity = station.identity
        if identity in exclude:
            reasons[identity] = (
                "manually excluded (overrides inclusion)"
                if identity in include
                else "manually excluded"
            )
        elif identity in include:
            manual.append(item)
        elif (
            preferred_available
            and station.classification == StationClassification.OFFICIAL
            and identity.provider != preferred_official_provider
        ):
            reasons[identity] = "other official catalogue preferred"
        elif item.geography.distance_km > policy.maximum_radius_km:
            reasons[identity] = "outside maximum search radius"
        else:
            eligible.append(item)

    limit = policy.target_maximum
    local = [
        item
        for item in eligible
        if item.geography.distance_km <= policy.initial_radius_km
    ]
    reference = None
    if not any(
        item.station.classification == StationClassification.OFFICIAL
        and item.geography.distance_km <= policy.maximum_radius_km
        and (
            not preferred_available
            or item.station.identity.provider == preferred_official_provider
        )
        for item in manual
    ):
        reference = next(
            (
                item
                for item in eligible
                if item.station.classification == StationClassification.OFFICIAL
            ),
            None,
        )

    automatic = local[:limit]
    if reference is not None and reference not in automatic:
        automatic = automatic[: limit - 1]
        automatic.append(reference)

    local_coverage: set[StationIdentity] = set()
    if len(local) > sum(
        item.geography.distance_km <= policy.initial_radius_km for item in automatic
    ):
        local_coverage = _fill_local_sector_gaps(automatic, local, manual, reference)

    for item in automatic:
        reason = "local core"
        if item is reference:
            reason = (
                "local core, official reference"
                if item.geography.distance_km <= policy.initial_radius_km
                else "official reference"
            )
        elif item.station.identity in local_coverage:
            reason = "geographic coverage"
        reasons[item.station.identity] = reason

    covered = {item.geography.sector for item in manual + automatic}
    remaining = sorted(
        (item for item in eligible if item.station.identity not in reasons),
        key=_coverage_order,
    )
    for item in remaining:
        if len(automatic) >= limit:
            break
        sector = item.geography.sector
        if sector is not None and sector not in covered:
            covered.add(sector)
            automatic.append(item)
            reasons[item.station.identity] = "geographic coverage"

    for item in remaining:
        if len(automatic) >= policy.desired_minimum:
            break
        if item.station.identity not in reasons:
            covered.add(item.geography.sector)
            automatic.append(item)
            reasons[item.station.identity] = "automatic station minimum"

    radius = max(
        (item.geography.distance_km for item in automatic),
        default=policy.initial_radius_km,
    )
    radius = max(radius, policy.initial_radius_km)
    for item in manual:
        reasons[item.station.identity] = (
            "manually included outside search radius"
            if item.geography.distance_km > radius
            else "manually included"
        )

    unselected_reason = (
        "automatic station limit reached"
        if len(automatic) >= limit
        else "selection goals satisfied"
    )
    decisions = tuple(
        StationDecision(item, reasons.get(item.station.identity, unselected_reason))
        for item in ordered
    )
    return StationSelection(
        tuple(manual + automatic),
        decisions,
        radius,
        tuple(sector for sector in Sector if sector not in covered),
        max(0, policy.desired_minimum - len(automatic)),
        tuple(sorted((set(include) | set(exclude)) - identities, key=_identity_order)),
    )
