from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest

from habiwise.home import Coordinates
from habiwise.weather import WeatherVariable as Variable
from habiwise.weather_observations import (
    MeasurementInterval,
    MetadataOrigin,
    ObservationQuality,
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
        (Coordinates(90, 45), Coordinates(89, 115), 111.195, None),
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


def test_six_local_stations_are_preserved_while_radius_expands_for_sectors() -> None:
    local = [station(f"north-{index}", 0.05) for index in range(6)]
    stations = local + [
        station("east", longitude=0.18),
        station("west", longitude=-0.2),
        station("another-north", 0.22),
        station("too far", longitude=1),
    ]
    result = select_stations(discover(stations))
    assert result == select_stations(discover(stations[::-1]))
    assert result.effective_radius_km == pytest.approx(22.239, abs=0.001)
    assert [item.station for item in result.selected[:6]] == local
    assert [item.station.display_name for item in result.selected[6:]] == [
        "east",
        "west",
    ]
    assert result.shortfall == 0
    assert result.uncovered_sectors == tuple(
        sector for sector in Sector if sector not in {Sector.N, Sector.E, Sector.W}
    )
    reasons = {
        item.candidate.station.display_name: item.reason for item in result.decisions
    }
    assert reasons["north-0"] == "local core"
    assert reasons["east"] == "geographic coverage"
    assert reasons["too far"] == "outside maximum search radius"


def test_insufficient_stations_and_coincident_station_dont_imply_coverage() -> None:
    result = select_stations(discover([station("coincident")]))
    assert len(result.selected) == 1
    assert result.shortfall == 5
    assert result.effective_radius_km == 15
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


def test_invalid_numeric_observation_does_not_confirm_recent_coverage() -> None:
    north = station("north", latitude=0.1)
    sample = WeatherObservation(
        north.identity,
        Variable.TEMPERATURE,
        12,
        NOW,
        NOW,
        quality=ObservationQuality.INVALID,
    )

    result = select_stations(discover([north], [sample]))

    (candidate,) = result.selected
    (assessment,) = candidate.variables
    assert assessment.status == "invalid"
    assert assessment.source_timestamp == NOW
    assert assessment.recent_numeric_timestamp is None
    assert Sector.N not in result.uncovered_sectors
    assert Sector.N in result.recent_uncovered_sectors


def test_tied_validity_times_use_the_later_retrieval_regardless_of_input_order() -> (
    None
):
    north = station("north", latitude=0.1)
    valid_at = NOW - timedelta(minutes=5)
    observations = [
        WeatherObservation(north.identity, Variable.TEMPERATURE, 8, valid_at, NOW),
        WeatherObservation(
            north.identity,
            Variable.TEMPERATURE,
            None,
            valid_at,
            NOW - timedelta(minutes=2),
        ),
        WeatherObservation(
            north.identity,
            Variable.TEMPERATURE,
            None,
            valid_at - timedelta(minutes=1),
            NOW,
        ),
    ]

    candidates = discover([north], observations)

    assert candidates == discover([north], observations[::-1])
    (candidate,) = candidates
    (assessment,) = candidate.variables
    assert assessment.status == "fresh"
    assert assessment.source_timestamp == valid_at
    assert assessment.recent_numeric_timestamp == valid_at


def test_equal_distance_at_selection_limit_is_ordered_by_provider_and_station_id() -> (
    None
):
    first = station("a", latitude=0.1, provider="first")
    second = station("b", latitude=0.1, provider="first")
    third = station("0", latitude=0.1, provider="second")
    candidates = discover([third, second, first])
    policy = SelectionPolicy(desired_minimum=2, target_maximum=2)

    result = select_stations(candidates, policy)

    assert result == select_stations(candidates[::-1], policy)
    assert [item.station.identity for item in result.selected] == [
        first.identity,
        second.identity,
    ]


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


def test_local_overflow_favors_distance_and_manual_selection_is_additional() -> None:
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
    assert tuple(item.station for item in result.selected) == (near, farther)
    assert result.effective_radius_km == 15
    assert tuple(item.reason for item in result.decisions) == (
        "local core",
        "local core",
        "automatic station limit reached",
        "outside maximum search radius",
    )

    manual = select_stations(
        candidates, SelectionPolicy(15, 15, 2, 2), include={near.identity}
    )
    assert tuple(item.station for item in manual.selected) == (near, farther, fresh)
    assert manual.selected[0].variables[0].status == "stale"
    assert not manual.selected[0].recent_variables


def test_official_reference_reserves_a_slot_when_local_core_is_full() -> None:
    near = station("near", 0.02)
    farther = station("farther", 0.04)
    official = station("reference", 0.25, classification=StationClassification.OFFICIAL)
    candidates = discover([farther, official, near])
    policy = SelectionPolicy(desired_minimum=2, target_maximum=2)
    result = select_stations(candidates, policy)
    assert [item.station for item in result.selected] == [near, official]
    assert result.effective_radius_km == pytest.approx(27.799, abs=0.001)
    assert result.decisions[-1].reason == "official reference"
    excluded = select_stations(candidates, policy, exclude={official.identity})
    assert [item.station for item in excluded.selected] == [near, farther]


def test_sector_selection_prefers_nearby_unknown_over_distant_fresh() -> None:
    near = station("catalogue", longitude=0.18)
    distant = station("fresh", longitude=0.3)
    stale = station("stale", latitude=-0.17)
    observations = [
        WeatherObservation(distant.identity, Variable.TEMPERATURE, 12, NOW, NOW),
        WeatherObservation(
            stale.identity, Variable.TEMPERATURE, 9, NOW - timedelta(hours=1), NOW
        ),
    ]
    result = select_stations(
        discover([near, distant, stale], observations),
        SelectionPolicy(desired_minimum=1),
    )
    assert [item.station for item in result.selected] == [near, stale]
    assert Sector.E not in result.uncovered_sectors
    assert Sector.S not in result.uncovered_sectors
    assert result.recent_uncovered_sectors == tuple(Sector)
    manual = select_stations(
        discover([near, distant, stale], observations),
        SelectionPolicy(desired_minimum=1),
        include={distant.identity},
    )
    assert manual.effective_radius_km == pytest.approx(18.903, abs=0.001)
    assert Sector.E not in manual.recent_uncovered_sectors
    assert Sector.S in manual.recent_uncovered_sectors


def test_full_sector_coverage_stops_before_automatic_limit() -> None:
    stations = [
        station("north", 0.1, classification=StationClassification.OFFICIAL),
        station("northeast", 0.1, 0.1),
        station("east", longitude=0.1),
        station("southeast", -0.1, 0.1),
        station("south", -0.1),
        station("southwest", -0.1, -0.1),
        station("west", longitude=-0.1),
        station("northwest", 0.1, -0.1),
    ]
    extra = station("unneeded", 0.18)
    result = select_stations(discover([extra, *stations]))
    assert {item.station for item in result.selected} == set(stations)
    assert result.uncovered_sectors == ()
    assert result.effective_radius_km == pytest.approx(15.725, abs=0.001)
    assert result.decisions[-1].reason == "selection goals satisfied"


def test_expansion_adds_same_sector_only_to_reach_minimum() -> None:
    core = station("core", 0.1)
    needed = station("needed", 0.18)
    extra = station("unneeded", 0.25)
    result = select_stations(
        discover([extra, needed, core]), SelectionPolicy(desired_minimum=2)
    )
    assert [item.station for item in result.selected] == [core, needed]
    assert [item.reason for item in result.decisions] == [
        "local core",
        "automatic station minimum",
        "selection goals satisfied",
    ]


def dense_network() -> tuple[list[WeatherStation], list[WeatherObservation]]:
    north = [station(f"north-{index:02}", 0.005 * index) for index in range(1, 15)]
    east_stale = station("east-stale", longitude=0.07)
    east = station("east-a", longitude=0.08)
    east_tied = station("east-b", longitude=0.08)
    south = station("south", -0.09)
    west = station("west", longitude=-0.1)
    northeast = station("northeast", 0.11, 0.11)
    official = station(
        "official", 0.17, -0.17, classification=StationClassification.OFFICIAL
    )
    outside = station("outside", -0.6)
    stations = [
        *north,
        east_stale,
        east,
        east_tied,
        south,
        west,
        northeast,
        official,
        outside,
    ]
    observations = [
        WeatherObservation(item.identity, Variable.TEMPERATURE, 0, valid_at, NOW)
        for item, valid_at in (
            (north[0], NOW),
            (south, NOW),
            (northeast, NOW),
            (east_stale, NOW - timedelta(hours=1)),
            (west, NOW - timedelta(hours=1)),
        )
    ]
    return stations, observations


def test_oversubscribed_core_covers_more_sectors_with_local_stations() -> None:
    stations, observations = dense_network()
    candidates = discover(stations, observations)
    result = select_stations(candidates)
    assert result == select_stations(reversed(candidates))
    assert [item.station.identity.station_id for item in result.selected] == [
        *(f"north-{index:02}" for index in range(1, 9)),
        "east-a",
        "south",
        "west",
        "official",
    ]
    assert result.uncovered_sectors == (Sector.NE, Sector.SE, Sector.SW)
    assert set(Sector) - set(result.recent_uncovered_sectors) == {Sector.N, Sector.S}
    assert result.effective_radius_km == pytest.approx(26.733, abs=0.001)
    assert result.shortfall == 0
    reasons = {
        item.candidate.station.identity.station_id: item.reason
        for item in result.decisions
    }
    assert (
        reasons["east-a"]
        == reasons["south"]
        == reasons["west"]
        == "geographic coverage"
    )
    assert (
        reasons["east-b"] == reasons["northeast"] == "automatic station limit reached"
    )
    assert reasons["official"] == "official reference"
    assert reasons["north-08"] == "local core"


def test_oversubscribed_core_counts_manual_coverage_and_respects_exclusions() -> None:
    stations, observations = dense_network()
    identities = {item.identity.station_id: item.identity for item in stations}
    candidates = discover(stations, observations)
    result = select_stations(
        candidates,
        include={identities["east-b"], identities["outside"], identities["west"]},
        exclude={identities["west"]},
    )
    assert [item.station.identity.station_id for item in result.selected] == [
        "east-b",
        "outside",
        *(f"north-{index:02}" for index in range(1, 12)),
        "official",
    ]
    assert set(Sector) - set(result.uncovered_sectors) == {
        Sector.N,
        Sector.E,
        Sector.S,
        Sector.NW,
    }
    assert set(Sector) - set(result.recent_uncovered_sectors) == {Sector.N}
    assert result.effective_radius_km == pytest.approx(26.733, abs=0.001)
    reasons = {
        item.candidate.station.identity.station_id: item.reason
        for item in result.decisions
    }
    assert reasons["east-b"] == "manually included"
    assert reasons["west"] == "manually excluded (overrides inclusion)"
    assert reasons["outside"] == "manually included outside search radius"


def test_balanced_oversubscribed_core_keeps_nearest_stations() -> None:
    stations = [
        station("north", 0.015),
        station("northeast", 0.012, 0.012),
        station("east", longitude=0.015),
        station("southeast", -0.012, 0.012),
        station("south", -0.015),
        station("southwest", -0.012, -0.012),
        station("west", longitude=-0.015),
        station("northwest", 0.012, -0.012),
        *(station(f"extra-{i}", 0.01 * i) for i in range(2, 9)),
    ]
    candidates = discover(stations)
    result = select_stations(candidates)
    assert result == select_stations(reversed(candidates))
    assert result.selected == candidates[:12]
    assert result.uncovered_sectors == ()
    assert result.recent_uncovered_sectors == tuple(Sector)
    assert result.effective_radius_km == 15
    assert all(item.reason == "local core" for item in result.decisions[:12])
