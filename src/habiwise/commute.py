"""Provider-neutral commute model: route estimates and traffic events on a route.

Route estimates come from a routing adapter (`here_routing`) and traffic events
from a situation adapter (`ndw_situations`). This module knows neither: it holds
the neutral types, filters events by place, direction and validity, and renders a
short summary. Missing values are `None` (unavailable), never zero.

An event that lies on the route is a *candidate*, not a proven cause of any
delay: the data sources do not say which event slows which road.
"""

import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from habiwise.geometry import Point, RouteIndex, angle_between, heading, plane

RouteKind = Literal["fastest", "alternative", "preferred"]
EventKind = Literal[
    "jam",
    "accident",
    "obstruction",
    "closure",
    "lane_restriction",
    "speed_limit",
    "roadwork",
]

NEAR_METRES = 40.0
SAME_DIRECTION_DEGREES = 45.0
OPPOSITE_DIRECTION_DEGREES = 135.0

_COORDINATE = re.compile(r"(-?\d{1,2}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)")


# -- private commute file --


@dataclass(frozen=True)
class Commute:
    """Origin, destination and optional pass-through waypoints, as 'lat,lon' text."""

    origin: str
    destination: str
    via: tuple[str, ...]
    timezone: str


def _coordinate(value: object, name: str) -> str:
    if not isinstance(value, str) or _COORDINATE.fullmatch(value.strip()) is None:
        raise ValueError(f"{name} must be a 'latitude,longitude' string.")
    lat, lon = (float(part) for part in value.split(","))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(f"{name} is outside the valid coordinate range.")
    return f"{lat},{lon}"


def load_commute(path: Path) -> Commute:
    """Read the private commute file. Error messages never contain its values."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise ValueError("The commute file cannot be read as TOML.") from None
    via = data.get("via", [])
    if not isinstance(via, list):
        raise ValueError("via must be a list of 'latitude,longitude' strings.")
    zone = data.get("timezone", "Europe/Amsterdam")
    try:
        ZoneInfo(zone)
    except (ValueError, OSError, KeyError):
        raise ValueError("timezone must be an IANA name.") from None
    return Commute(
        _coordinate(data.get("origin"), "origin"),
        _coordinate(data.get("destination"), "destination"),
        tuple(_coordinate(item, "via") for item in via),
        zone,
    )


# -- neutral route estimates --


@dataclass(frozen=True)
class Route:
    """One route with its duration estimates in seconds (None when unavailable)."""

    kind: RouteKind
    departure: datetime
    seconds: int  # live and predicted traffic for this departure
    typical_seconds: int | None
    free_flow_seconds: int | None
    length_m: int | None
    road_numbers: tuple[str, ...]
    path: tuple[Point, ...]

    @property
    def delay_seconds(self) -> int | None:
        """Seconds lost to traffic compared with free flow."""
        return (
            None
            if self.free_flow_seconds is None
            else self.seconds - self.free_flow_seconds
        )

    @property
    def versus_typical_seconds(self) -> int | None:
        """Seconds slower (positive) or faster than typical for this time of day."""
        return (
            None
            if self.typical_seconds is None
            else self.seconds - self.typical_seconds
        )


@dataclass(frozen=True)
class LaterDeparture:
    minutes_ahead: int
    route: Route | None  # None: unavailable


@dataclass(frozen=True)
class CommuteEstimate:
    """What one on-demand request set returned. `preferred` needs configured waypoints."""

    fastest: Route | None
    alternatives: tuple[Route, ...]
    preferred: Route | None
    later: tuple[LaterDeparture, ...]
    problems: tuple[str, ...]
    requests_sent: int

    @property
    def pinned(self) -> Route | None:
        """The route later departures follow: the preferred one when configured."""
        return self.preferred or self.fastest


# -- neutral traffic events --


@dataclass(frozen=True)
class TrafficEvent:
    kind: EventKind
    vertices: tuple[Point, ...]
    bearing: float | None  # compass degrees of travel for point events
    start: datetime | None
    end: datetime | None  # None: open-ended
    updated: datetime | None
    queue_m: int | None = None


@dataclass(frozen=True)
class RouteEvent:
    event: TrafficEvent
    distance_m: float
    direction: Literal["same", "unknown"]


@dataclass(frozen=True)
class EventsOnRoute:
    """Candidate events on a route and what was left out, so the filter is explicit."""

    candidates: tuple[RouteEvent, ...]
    opposite_direction: int
    other_angle: int
    not_valid: int


def _valid_during(event: TrafficEvent, begin: datetime, finish: datetime) -> bool:
    return (event.start is None or event.start <= finish) and (
        event.end is None or event.end >= begin
    )


def _event_heading(event: TrafficEvent, vertex: int) -> float | None:
    if event.bearing is not None:
        return event.bearing
    if len(event.vertices) < 2:
        return None
    a, b = (
        (vertex, vertex + 1)
        if vertex + 1 < len(event.vertices)
        else (vertex - 1, vertex)
    )
    dx, dy = plane(event.vertices[b], event.vertices[a])
    return heading(dx, dy) if (dx or dy) else None


def events_on_route(route: Route, events: Iterable[TrafficEvent]) -> EventsOnRoute:
    """Keep events valid while driving, within 40 m of the route and not opposing it.

    Validity is checked against the window from departure to estimated arrival. The
    opposite carriageway and crossing roads are counted, not returned.
    """
    begin = route.departure
    finish = begin + timedelta(seconds=route.seconds)
    index = RouteIndex(route.path)
    candidates: list[RouteEvent] = []
    opposite = other = invalid = 0
    for event in events:
        best: tuple[float, int, float] | None = None
        for number, vertex in enumerate(event.vertices):
            hit = index.nearest(vertex, NEAR_METRES)
            if hit is not None and (best is None or hit[0] < best[0]):
                best = (hit[0], number, hit[2])
        if best is None:
            continue
        if not _valid_during(event, begin, finish):
            invalid += 1
            continue
        distance, vertex_number, route_heading = best
        event_heading = _event_heading(event, vertex_number)
        if event_heading is None:
            candidates.append(RouteEvent(event, distance, "unknown"))
            continue
        difference = angle_between(route_heading, event_heading)
        if difference < SAME_DIRECTION_DEGREES:
            candidates.append(RouteEvent(event, distance, "same"))
        elif difference > OPPOSITE_DIRECTION_DEGREES:
            opposite += 1
        else:
            other += 1
    return EventsOnRoute(tuple(candidates), opposite, other, invalid)


# -- text summary (no coordinates, names or provider text) --


def _minutes(seconds: int | None) -> str:
    return "unavailable" if seconds is None else f"{round(seconds / 60)} min"


def _signed(seconds: int | None) -> str:
    return "unavailable" if seconds is None else f"{round(seconds / 60):+d} min"


def describe_route(label: str, route: Route | None) -> str:
    if route is None:
        return f"{label}: unavailable"
    length = (
        "unavailable" if route.length_m is None else f"{route.length_m / 1000:.1f} km"
    )
    roads = f", via {' '.join(route.road_numbers)}" if route.road_numbers else ""
    return (
        f"{label}: {_minutes(route.seconds)} ({length}{roads}); "
        f"typical {_minutes(route.typical_seconds)}, free-flow {_minutes(route.free_flow_seconds)}, "
        f"vs typical {_signed(route.versus_typical_seconds)}, "
        f"lost to traffic {_signed(route.delay_seconds)}"
    )


def describe_events(found: EventsOnRoute, now: datetime) -> list[str]:
    lines = [
        f"{len(found.candidates)} traffic event(s) on the route in your direction "
        f"(candidates, proximity only, not proof of the cause); left out: "
        f"{found.opposite_direction} on the opposite carriageway, {found.other_angle} "
        f"crossing, {found.not_valid} not valid during the drive"
    ]
    for item in sorted(found.candidates, key=lambda c: (c.event.kind, c.distance_m)):
        event = item.event
        until = (
            "open-ended"
            if event.end is None
            else f"until {event.end.isoformat(timespec='minutes')}"
        )
        age = ""
        if event.updated is not None:
            age = f", updated {max(0, round((now - event.updated).total_seconds() / 60))} min ago"
        queue = "" if event.queue_m is None else f", queue {event.queue_m} m"
        direction = "" if item.direction == "same" else ", direction unknown"
        lines.append(f"  - {event.kind} ({until}{age}{queue}){direction}")
    return lines


def describe_estimate(estimate: CommuteEstimate) -> list[str]:
    lines = [describe_route("Fastest route", estimate.fastest)]
    if estimate.preferred is not None:
        lines.append(
            describe_route("Preferred route (your waypoints)", estimate.preferred)
        )
    else:
        lines.append("Preferred route: not configured (add `via` waypoints)")
    for number, route in enumerate(estimate.alternatives, start=1):
        lines.append(describe_route(f"Alternative {number}", route))
    for later in estimate.later:
        lines.append(
            describe_route(f"Leaving in {later.minutes_ahead} min", later.route)
        )
    lines.extend(f"Problem: {problem}" for problem in estimate.problems)
    lines.append(f"HERE requests sent: {estimate.requests_sent}")
    return lines
