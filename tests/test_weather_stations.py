from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest

from habiwise.home import Coordinates
from habiwise.weather import WeatherVariable as Variable
from habiwise.weather_observations import (
    MeasurementInterval,
    MetadataOrigin,
    StationClassification,
    StationIdentity,
    StationMetadata,
    WeatherObservation,
    WeatherStation,
)
from habiwise.weather_stations import (
    Sector,
    SelectionPolicy,
    StationCandidate,
    discover_stations,
    geographic_position,
    sector_for,
    select_stations,
)

HOME = Coordinates(0, 0)
NOW = datetime(2026, 12, 14, 15, tzinfo=UTC)


def station(
    name: str,
    latitude: float = 0,
    longitude: float = 0,
    *,
    provider: str = "fictional",
    classification: StationClassification = StationClassification.COMMUNITY,
) -> WeatherStation:
    return WeatherStation(
        StationIdentity(provider, name),
        name,
        Coordinates(latitude, longitude),
        classification,
    )


def discover(
    stations: Sequence[WeatherStation],
    observations: Sequence[WeatherObservation] = (),
) -> tuple[StationCandidate, ...]:
    return discover_stations(
        HOME,
        stations,
        observations,
        reference_time=NOW,
        bucket_start_providers={"bucket"},
    )


@pytest.mark.parametrize(
    ("origin", "point", "distance", "bearing"),
    [
        (HOME, Coordinates(0, 1), 111.195, 90),
        (HOME, Coordinates(-1, 0), 111.195, 180),
        (Coordinates(0, 179), Coordinates(0, -179), 222.390, 90),
        (Coordinates(89, 0), Coordinates(89, 90), 157.250, 45.004),
        (Coordinates(52, 4), Coordinates(52, 4), 0, None),
        (Coordinates(90, 45), Coordinates(90, 115), 0, None),
        (Coordinates(0, 180), Coordinates(0, -180), 0, None),
        (HOME, Coordinates(0, 180), 20015.114, None),
    ],
)
def test_geography(
    origin: Coordinates, point: Coordinates, distance: float, bearing: float | None
) -> None:
    result = geographic_position(origin, point)
    assert result.distance_km == pytest.approx(distance, abs=0.001)
    if bearing is None:
        assert result.bearing_degrees is None
        assert result.sector is None
    else:
        assert result.bearing_degrees == pytest.approx(bearing, abs=0.001)


@pytest.mark.parametrize(
    ("bearing", "sector"),
    [
        (0, Sector.N),
        (22.499, Sector.N),
        (22.5, Sector.NE),
        (67.5, Sector.E),
        (112.5, Sector.SE),
        (157.5, Sector.S),
        (202.5, Sector.SW),
        (247.5, Sector.W),
        (292.5, Sector.NW),
        (337.5, Sector.N),
        (359.99, Sector.N),
    ],
)
def test_compass_boundaries(bearing: float, sector: Sector) -> None:
    assert sector_for(bearing) is sector


def test_radius_expands_only_as_needed_and_uses_distinct_sectors() -> None:
    stations = [
        station("north-b", 0.05),
        station("north-a", 0.05),
        station("east", longitude=0.18),
        station("west", longitude=-0.2),
        station("too far", longitude=1),
    ]
    policy = SelectionPolicy(desired_minimum=3, target_maximum=3)
    result = select_stations(discover(stations), policy)
    assert result == select_stations(discover(stations[::-1]), policy)
    assert result.effective_radius_km == pytest.approx(20.015, abs=0.001)
    assert [item.station.display_name for item in result.selected] == [
        "north-a",
        "east",
        "north-b",
    ]
    assert result.shortfall == 0
    assert result.uncovered_sectors == tuple(
        sector for sector in Sector if sector not in {Sector.N, Sector.E}
    )
    assert {
        item.candidate.station.display_name: item.reason for item in result.decisions
    }["too far"] == "outside search radius"


def test_insufficient_stations_and_coincident_station_dont_imply_coverage() -> None:
    result = select_stations(discover([station("coincident")]))
    assert len(result.selected) == 1
    assert result.shortfall == 5
    assert result.effective_radius_km == 50
    assert result.uncovered_sectors == tuple(Sector)


def test_variable_assessments_preserve_timestamp_and_numeric_availability() -> None:
    from dataclasses import replace

    bucket = replace(
        station("bucket", provider="bucket"),
        supported_variables=StationMetadata(
            MetadataOrigin.REPORTED, frozenset({Variable.WIND_GUST})
        ),
    )
    official = station("interval")
    edge = NOW - timedelta(minutes=30)
    older = edge - timedelta(minutes=1)
    end = MeasurementInterval(start=older, end=edge)
    start = MeasurementInterval(start=older, end=older + timedelta(minutes=5))
    obs = [
        WeatherObservation(bucket.identity, Variable.TEMPERATURE, 0, edge, NOW),
        WeatherObservation(bucket.identity, Variable.TEMPERATURE, None, NOW, NOW),
        WeatherObservation(
            bucket.identity, Variable.PRECIPITATION, 0, older, NOW, start
        ),
        WeatherObservation(
            bucket.identity, Variable.WIND_SPEED, 1, NOW + timedelta(minutes=1), NOW
        ),
        WeatherObservation(official.identity, Variable.TEMPERATURE, 0, edge, NOW, end),
    ]
    candidates = {c.station.identity: c for c in discover([bucket, official], obs)}
    assessments = {
        item.variable: item for item in candidates[bucket.identity].variables
    }
    assert assessments[Variable.TEMPERATURE].status == "missing"
    assert assessments[Variable.TEMPERATURE].recent_numeric_timestamp == edge
    assert assessments[Variable.PRECIPITATION].status == "stale"
    assert assessments[Variable.PRECIPITATION].timestamp_basis == "bucket start"
    assert assessments[Variable.PRECIPITATION].source_timestamp == older
    assert assessments[Variable.WIND_SPEED].status == "future"
    assert assessments[Variable.WIND_SPEED].recent_numeric_timestamp is None
    assert assessments[Variable.WIND_GUST].status == "unknown"
    (assessment,) = candidates[official.identity].variables
    assert assessment.status == "fresh"
    assert assessment.timestamp_basis == "interval end"


def test_manual_preferences_preserve_availability_and_exclusion_wins() -> None:
    distant = station("manual", longitude=2)
    excluded = station("excluded", longitude=0.05)
    absent = StationIdentity("fictional", "absent")
    result = select_stations(
        discover([distant, excluded]),
        include={distant.identity, excluded.identity, absent},
        exclude={excluded.identity},
    )
    (selected,) = result.selected
    assert selected.station.identity == distant.identity
    assert not selected.variables
    assert result.unknown_preferences == (absent,)
    reasons = {
        item.candidate.station.identity: item.reason for item in result.decisions
    }
    assert reasons[distant.identity] == "manually included outside search radius"
    assert reasons[excluded.identity] == "manually excluded (overrides inclusion)"


def test_official_provider_preference_does_not_merge_identities() -> None:
    office = StationClassification.OFFICIAL
    preferred = station("same", 0.05, provider="reference", classification=office)
    possible_duplicate = station("same", 0.05, provider="bucket", classification=office)
    community = station("community", -0.05, provider="bucket")
    candidates = discover([preferred, possible_duplicate, community])
    result = select_stations(candidates, preferred_official_provider="reference")
    assert {c.station.identity for c in result.selected} == {
        preferred.identity,
        community.identity,
    }
    assert any(
        item.reason == "other official catalogue preferred" for item in result.decisions
    )
    fallback = select_stations(
        discover([possible_duplicate, community]),
        preferred_official_provider="reference",
    )
    assert {c.station.identity for c in fallback.selected} == {
        possible_duplicate.identity,
        community.identity,
    }
    manual = select_stations(
        candidates,
        preferred_official_provider="reference",
        include={possible_duplicate.identity},
    )
    assert len(manual.selected) == 3


def test_fixed_radius_and_priority_within_one_sector() -> None:
    near = station("stale", latitude=0.01)
    farther = station("unknown", latitude=0.02)
    fresh = station("fresh", latitude=0.03)
    outside = station("outside", latitude=0.2)
    observations = [
        WeatherObservation(
            near.identity,
            Variable.TEMPERATURE,
            12,
            NOW - timedelta(hours=1),
            NOW,
        ),
        WeatherObservation(fresh.identity, Variable.TEMPERATURE, 0, NOW, NOW),
    ]
    candidates = discover([outside, fresh, farther, near], observations)
    result = select_stations(candidates, SelectionPolicy(15, 15, 2, 2))
    assert tuple(item.station for item in result.selected) == (fresh, farther)
    assert result.effective_radius_km == 15
    assert tuple(item.reason for item in result.decisions) == (
        "automatic station limit reached",
        "selected by measurement availability and distance",
        "selected to cover geographic sector",
        "outside search radius",
    )

    manual = select_stations(
        candidates, SelectionPolicy(15, 15, 2, 2), include={near.identity}
    )
    assert tuple(item.station for item in manual.selected) == (near, fresh, farther)
    assert manual.selected[0].variables[0].status == "stale"
    assert not manual.selected[0].recent_variables
