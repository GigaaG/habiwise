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
    base_map: bool = True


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
    base_map = data.get("base_map", True)
    if not isinstance(base_map, bool):
        raise ValueError("base_map must be true or false.")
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
        base_map,
    )


# -- neutral route estimates --


def parse_arrive_by(text: str, now: datetime) -> datetime:
    """A local HH:MM time on today's date (the date of `now`).

    A time that has already passed stays in the past: the advisor then reports the
    deadline as missed. It is never moved to tomorrow, which would hide the miss.
    """
    try:
        hour, minute = (int(part) for part in text.split(":"))
        return now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    except ValueError:
        raise ValueError("--arrive-by must be a time such as 09:00.") from None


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
    def arrival(self) -> datetime:
        """Estimated arrival: departure plus the estimated duration."""
        return self.departure + timedelta(seconds=self.seconds)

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
    situation: str | None = None  # provider id shared by records of one situation


@dataclass(frozen=True)
class RouteSituation:
    """One traffic situation on the route, merged from its records where identifiable."""

    situation: str | None
    kinds: tuple[EventKind, ...]
    distance_m: float
    start: datetime | None
    end: datetime | None  # None: open-ended
    updated: datetime | None
    queue_m: int | None
    at: Point | None = None  # where it touches the route (latitude, longitude)


@dataclass(frozen=True)
class EventsOnRoute:
    """Situations on a route, split by how sure the direction is, and what was left out.

    `confirmed` travel in your direction. `unconfirmed` lie on the route but their
    direction is unknown, so they may or may not apply. The counts are situations.
    """

    confirmed: tuple[RouteSituation, ...]
    unconfirmed: tuple[RouteSituation, ...]
    opposite_direction: int
    other_angle: int
    not_valid: int


Relation = Literal["same", "unknown", "opposite", "other"]
_Match = tuple[TrafficEvent, float, Relation, Point]
_PRIORITY = ("same", "unknown", "opposite", "other")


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


def _merge(matches: list[_Match]) -> RouteSituation:
    events = [match[0] for match in matches]
    starts = [e.start for e in events if e.start is not None]
    updates = [e.updated for e in events if e.updated is not None]
    queues = [e.queue_m for e in events if e.queue_m is not None]
    return RouteSituation(
        situation=events[0].situation,
        kinds=tuple(sorted({e.kind for e in events})),
        distance_m=min(match[1] for match in matches),
        start=min(starts) if starts else None,
        end=None
        if any(e.end is None for e in events)
        else max(e.end for e in events if e.end),
        updated=max(updates) if updates else None,
        queue_m=max(queues) if queues else None,
        at=min(matches, key=lambda match: match[1])[3],
    )


def events_on_route(route: Route, events: Iterable[TrafficEvent]) -> EventsOnRoute:
    """Keep situations valid while driving, within 40 m of the route, by direction.

    Validity is checked against the window from departure to estimated arrival.
    Records of one provider situation (for example both carriageways of roadworks)
    count once: the situation is confirmed when any record travels your way,
    unconfirmed when only unknown-direction records do, and otherwise it is left
    out as opposite or crossing. Left-out situations are counted, not returned.
    """
    begin, finish = route.departure, route.arrival
    index = RouteIndex(route.path)
    groups: dict[object, list[_Match]] = {}
    expired: set[object] = set()
    for number, event in enumerate(events):
        key: object = (
            event.situation if event.situation is not None else ("event", number)
        )
        best: tuple[float, int, float] | None = None
        for position, vertex in enumerate(event.vertices):
            hit = index.nearest(vertex, NEAR_METRES)
            if hit is not None and (best is None or hit[0] < best[0]):
                best = (hit[0], position, hit[2])
        if best is None:
            continue
        if not _valid_during(event, begin, finish):
            expired.add(key)
            continue
        distance, vertex_number, route_heading = best
        event_heading = _event_heading(event, vertex_number)
        relation: Relation
        if event_heading is None:
            relation = "unknown"
        else:
            difference = angle_between(route_heading, event_heading)
            relation = (
                "same"
                if difference < SAME_DIRECTION_DEGREES
                else "opposite"
                if difference > OPPOSITE_DIRECTION_DEGREES
                else "other"
            )
        groups.setdefault(key, []).append(
            (event, distance, relation, event.vertices[vertex_number])
        )
    confirmed: list[RouteSituation] = []
    unconfirmed: list[RouteSituation] = []
    opposite = other = 0
    for matches in groups.values():
        best_relation = min((m[2] for m in matches), key=_PRIORITY.index)
        chosen = [m for m in matches if m[2] == best_relation]
        if best_relation == "same":
            confirmed.append(_merge(chosen))
        elif best_relation == "unknown":
            unconfirmed.append(_merge(chosen))
        elif best_relation == "opposite":
            opposite += 1
        else:
            other += 1
    return EventsOnRoute(
        tuple(confirmed),
        tuple(unconfirmed),
        opposite,
        other,
        len(expired - set(groups)),
    )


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


def _describe_situation(item: RouteSituation, now: datetime) -> str:
    until = (
        "open-ended"
        if item.end is None
        else f"until {item.end.isoformat(timespec='minutes')}"
    )
    age = ""
    if item.updated is not None:
        minutes = max(0, round((now - item.updated).total_seconds() / 60))
        age = f", updated {minutes} min ago"
    queue = "" if item.queue_m is None else f", queue {item.queue_m} m"
    return f"  - {' + '.join(item.kinds)} ({until}{age}{queue})"


def describe_events(found: EventsOnRoute, now: datetime) -> list[str]:
    lines = [
        f"{len(found.confirmed)} reported situation(s) on the route in your direction "
        "(candidates, proximity only, not proof of the cause); "
        f"{len(found.unconfirmed)} more on the route with unknown direction; "
        f"left out: {found.opposite_direction} on the opposite carriageway, "
        f"{found.other_angle} crossing, {found.not_valid} not valid during the drive"
    ]
    lines.extend(
        _describe_situation(item, now)
        for item in sorted(found.confirmed, key=lambda i: i.distance_m)
    )
    if found.unconfirmed:
        lines.append("  direction unknown (may not apply):")
        lines.extend(
            _describe_situation(item, now)
            for item in sorted(found.unconfirmed, key=lambda i: i.distance_m)
        )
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
