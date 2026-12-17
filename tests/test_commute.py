"""Commute model: event filtering by place, direction and validity."""

import math
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from _here_support import NOW, ROUTE, commute_file

from habiwise.commute import (
    CommuteEstimate,
    EventKind,
    Route,
    TrafficEvent,
    describe_estimate,
    describe_events,
    events_on_route,
    load_commute,
)
from habiwise.geometry import Point, RouteIndex, nearest_on_route

# The fictional route runs about 32 degrees east of north.
FORWARD, BACKWARD, SIDEWAYS = 32.0, 212.0, 120.0
MIDDLE = ROUTE[10]


def route(seconds: int = 900) -> Route:
    return Route("fastest", NOW, seconds, 800, 700, 20000, ("A99",), tuple(ROUTE))


def event(
    vertices: tuple[Point, ...] = (MIDDLE,),
    bearing: float | None = FORWARD,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    kind: EventKind = "accident",
    situation: str | None = None,
) -> TrafficEvent:
    return TrafficEvent(kind, vertices, bearing, start, end, None, None, situation)


@pytest.mark.parametrize(
    ("bearing", "confirmed", "unconfirmed", "opposite", "other"),
    [
        (FORWARD, 1, 0, 0, 0),
        (BACKWARD, 0, 0, 1, 0),
        (SIDEWAYS, 0, 0, 0, 1),
        (None, 0, 1, 0, 0),  # direction unknown: kept apart from confirmed
    ],
)
def test_point_events_are_split_by_direction(
    bearing: float | None, confirmed: int, unconfirmed: int, opposite: int, other: int
) -> None:
    found = events_on_route(route(), [event(bearing=bearing)])
    assert (
        len(found.confirmed),
        len(found.unconfirmed),
        found.opposite_direction,
        found.other_angle,
    ) == (confirmed, unconfirmed, opposite, other)


def test_line_events_take_their_direction_from_the_vertex_order() -> None:
    forward = tuple(ROUTE[8:13])
    found = events_on_route(
        route(),
        [
            event(forward, None, situation="a"),
            event(forward[::-1], None, situation="b"),
        ],
    )
    assert len(found.confirmed) == 1 and found.opposite_direction == 1


def test_records_of_one_situation_count_once_and_the_confirmed_one_wins() -> None:
    forward = tuple(ROUTE[8:13])
    found = events_on_route(
        route(),
        [
            # roadworks recorded as lane restriction on both carriageways plus a speed limit
            event(forward, None, kind="lane_restriction", situation="works"),
            event(forward[::-1], None, kind="lane_restriction", situation="works"),
            event((MIDDLE,), FORWARD, kind="speed_limit", situation="works"),
            event((MIDDLE,), None, kind="accident", situation="unsure"),
            event((MIDDLE,), BACKWARD, kind="accident", situation="unsure"),
            event((MIDDLE,), BACKWARD, kind="accident", situation="other-side"),
            event((MIDDLE,), BACKWARD, kind="accident", situation="other-side"),
        ],
    )
    assert len(found.confirmed) == 1
    assert found.confirmed[0].kinds == ("lane_restriction", "speed_limit")
    assert [s.situation for s in found.unconfirmed] == [
        "unsure"
    ]  # unknown beats opposite
    assert found.opposite_direction == 1  # two records, one situation


def test_a_merged_situation_reports_its_window_queue_and_nearest_distance() -> None:
    first = event(
        (MIDDLE,),
        FORWARD,
        kind="jam",
        situation="x",
        start=NOW,
        end=NOW + timedelta(minutes=5),
    )
    second = TrafficEvent(
        "jam", (ROUTE[10],), FORWARD, NOW - timedelta(hours=1), None, NOW, 800, "x"
    )
    merged = events_on_route(route(), [first, second]).confirmed[0]
    assert merged.start == NOW - timedelta(hours=1) and merged.end is None
    assert merged.queue_m == 800 and merged.updated == NOW and merged.distance_m < 1


def test_events_far_from_the_route_are_ignored_not_counted() -> None:
    far = (MIDDLE[0], MIDDLE[1] + 0.001)  # about 70 m sideways: a parallel road
    nowhere = (MIDDLE[0] + 0.1, MIDDLE[1])
    found = events_on_route(route(), [event((far,)), event((nowhere,))])
    assert found.confirmed == () and found.unconfirmed == ()
    assert found.opposite_direction == 0


@pytest.mark.parametrize(
    ("start", "end", "valid"),
    [
        (None, None, True),  # open-ended
        (NOW - timedelta(hours=1), None, True),
        (
            NOW + timedelta(minutes=10),
            NOW + timedelta(hours=1),
            True,
        ),  # begins en route
        (NOW + timedelta(hours=1), None, False),  # starts after arrival
        (NOW - timedelta(hours=2), NOW - timedelta(hours=1), False),  # already over
    ],
)
def test_events_must_be_valid_during_the_drive(
    start: datetime | None, end: datetime | None, valid: bool
) -> None:
    found = events_on_route(route(), [event(start=start, end=end)])
    assert (len(found.confirmed), found.not_valid) == ((1, 0) if valid else (0, 1))


def test_the_grid_index_agrees_with_a_brute_force_search() -> None:
    zigzag = [(52.0 + i * 0.0007, 5.0 + (0.002 if i % 2 else 0.0)) for i in range(40)]
    index = RouteIndex(zigzag)
    for i in range(300):
        probe = (52.0 + (i % 30) * 0.001, 5.0 + (i % 7) * 0.0006 - 0.001)
        distance, segment, direction = nearest_on_route(zigzag, probe)
        hit = index.nearest(probe, 100.0)
        if distance <= 100.0:
            assert hit is not None
            assert hit[0] == pytest.approx(distance) and hit[2] == pytest.approx(
                direction
            )
        else:
            assert hit is None
    with pytest.raises(ValueError, match="reach"):
        index.nearest(zigzag[0], 500.0)


def test_summary_shows_unavailable_values_and_no_coordinates() -> None:
    bare = Route("fastest", NOW, 1800, None, None, None, (), ())
    lines = describe_estimate(
        CommuteEstimate(bare, (), None, (), ("fastest: HTTP 429",), 1)
    )
    text = "\n".join(lines)
    assert "typical unavailable" in text and "lost to traffic unavailable" in text
    assert "Preferred route: not configured" in text and "HTTP 429" in text
    found = events_on_route(route(), [event(kind="jam")])
    events = "\n".join(describe_events(found, NOW))
    assert "candidates, proximity only, not proof" in events and "jam" in events
    assert "unknown direction" in events
    assert not any(str(m) in text + events for m in (MIDDLE[0], MIDDLE[1]))


@pytest.mark.parametrize(
    "content",
    [
        'destination = "52.2,5.2"',
        'origin = "52.123,5.123x"\ndestination = "52.2,5.2"',
        'origin = "91.123,5.123"\ndestination = "52.2,5.2"',
        'origin = "52.123,5.123"\ndestination = "52.2,5.2"\nvia = "52.5,5.5"',
        'origin = "52.123,5.123"\ndestination = "52.2,5.2"\ntimezone = "Mars/Base"',
        "not = toml = at all 52.123",
    ],
)
def test_a_bad_commute_file_is_rejected_without_echoing_values(
    content: str, tmp_path: Path
) -> None:
    path = tmp_path / "commute.local.toml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError) as error:
        load_commute(path)
    assert "52.123" not in str(error.value) and "91.123" not in str(error.value)


def test_a_good_commute_file_loads(tmp_path: Path) -> None:
    commute = load_commute(commute_file(tmp_path, via=True))
    assert len(commute.via) == 1 and commute.timezone == "Europe/Amsterdam"
    assert math.isclose(float(commute.origin.split(",")[0]), 52.01)
