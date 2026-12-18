"""The commute block of the Morning Studio snapshot.

Turns one on-demand commute estimate and the departure advice into display-neutral
data: durations, arrival times, the advice as codes (clients write the words),
reported situations and a route drawing.

The drawing holds metres east and north of the middle of the routes, never
latitude and longitude, so the snapshot contains no address or coordinates. It is
the true shape and scale of the route with north up; a client that wants a base
map anchors it itself, from its own private configuration.

The stored block is derived from provider results and is short lived: it is shown
as real for 15 minutes, as stale until two hours, and then discarded when the
snapshot is next built. Nothing is requested here; see `refresh` for the bounded
request set.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from habiwise import here_routing, pdok_brt
from habiwise.basemap import Viewport
from habiwise.commute import (
    Commute,
    CommuteEstimate,
    EventsOnRoute,
    Route,
    events_on_route,
    parse_arrive_by,
)
from habiwise.departure_advisor import Advice, advise, cause_of
from habiwise.geometry import Point, plane
from habiwise.ndw_situations import SituationsUnavailable, fetch_situations

FRESH = timedelta(minutes=15)
"""Estimates are real this long after they were retrieved."""
STALE_LIMIT = timedelta(hours=2)
"""After this the block is dropped: a departure advice for a past start is useless."""
MIN_REFRESH_INTERVAL = timedelta(minutes=10)
"""At most one request set per interval, whatever the previous outcome."""
DRAWING_TOLERANCE_M = 25.0
MAX_DRAWING_POINTS = 400

type Block = dict[str, Any]


def unavailable(reason: str) -> Block:
    return {"provenance": "unavailable", "reason": reason}


def evaluate(record: Mapping[str, Any] | None, now: datetime, *, missing: str) -> Block:
    """Label a stored block real, stale or unavailable at `now`; never extend it."""
    if record is None:
        return unavailable(missing)
    retrieved = datetime.fromisoformat(record["retrievedAt"])
    age = now - retrieved
    if age < timedelta(minutes=-2):
        return unavailable("clock")  # retrieved in the future: not trustworthy
    if age > STALE_LIMIT:
        return unavailable("expired")
    block = dict(record)
    block["provenance"] = "real" if age <= FRESH else "stale"
    block["freshMinutes"] = int(FRESH.total_seconds() // 60)
    block["staleMinutes"] = int(STALE_LIMIT.total_seconds() // 60)
    return block


# -- building the block ---------------------------------------------------------


def _clock(moment: datetime, timezone: tzinfo) -> str:
    return moment.astimezone(timezone).isoformat()


def _minutes(seconds: int | None) -> int | None:
    return None if seconds is None else round(seconds / 60)


def _simplify(points: Sequence[tuple[float, float]], tolerance: float) -> list[int]:
    """Indexes kept by Douglas-Peucker simplification (iterative)."""
    if len(points) < 3:
        return list(range(len(points)))
    keep = {0, len(points) - 1}
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        ax, ay = points[first]
        bx, by = points[last]
        length = math.hypot(bx - ax, by - ay)
        far, worst = -1, tolerance
        for i in range(first + 1, last):
            px, py = points[i]
            if length == 0:
                d = math.hypot(px - ax, py - ay)
            else:
                d = abs((bx - ax) * (ay - py) - (ax - px) * (by - ay)) / length
            if d > worst:
                far, worst = i, d
        if far >= 0:
            keep.add(far)
            stack += [(first, far), (far, last)]
    return sorted(keep)


def _drawing(routes: Sequence[Route], origin: Point) -> list[list[list[int]]]:
    drawn = []
    for route in routes:
        local = [plane(point, origin) for point in route.path]
        tolerance = DRAWING_TOLERANCE_M
        kept = _simplify(local, tolerance)
        while len(kept) > MAX_DRAWING_POINTS:
            tolerance *= 1.5
            kept = _simplify(local, tolerance)
        drawn.append([[round(local[i][0]), round(local[i][1])] for i in kept])
    return drawn


def _origin(routes: Sequence[Route]) -> Point | None:
    points = [point for route in routes for point in route.path]
    if not points:
        return None
    lats = [p[0] for p in points]
    lons = [p[1] for p in points]
    return ((min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2)


def _route(route: Route, base: Route, timezone: tzinfo) -> Block:
    return {
        "minutes": _minutes(route.seconds),
        "arrival": _clock(route.arrival, timezone),
        "sooner": _minutes(int((base.arrival - route.arrival).total_seconds())),
        "roads": list(route.road_numbers),
        "km": None if route.length_m is None else round(route.length_m / 1000, 1),
    }


def build(
    estimate: CommuteEstimate,
    advice: Advice,
    found: EventsOnRoute | None,
    *,
    retrieved_at: datetime,
    timezone: tzinfo,
    latest_arrival: datetime | None,
    tiles: pdok_brt.TileStore | None = None,
) -> Block | None:
    """Describe an estimate, or None when there is no route to describe."""
    base = estimate.pinned
    if base is None:
        return None
    others = [
        r for r in (estimate.fastest, *estimate.alternatives) if r and r is not base
    ]
    origin = _origin([base, *others])
    cause = cause_of(base, found)
    chosen = advice.chosen
    option: Block | None = None
    if chosen is not None:
        if chosen.route is base:
            option = {"kind": "now"}
        elif chosen.route in others:
            option = {"kind": "alternative", "index": others.index(chosen.route)}
        else:
            ahead = next(
                (
                    item.minutes_ahead
                    for item in estimate.later
                    if item.route is chosen.route
                ),
                None,
            )
            option = {"kind": "later", "minutesAhead": ahead}
    block: Block = {
        "source": "here-routing+ndw" if found is not None else "here-routing",
        "retrievedAt": _clock(retrieved_at, timezone),
        "timezone": getattr(timezone, "key", "UTC"),
        "preferred": estimate.preferred is not None,
        "journey": {
            "departure": _clock(base.departure, timezone),
            "arrival": _clock(base.arrival, timezone),
            "minutes": _minutes(base.seconds),
            "typicalMinutes": _minutes(base.typical_seconds),
            "freeFlowMinutes": _minutes(base.free_flow_seconds),
            "roads": list(base.road_numbers),
            "km": None if base.length_m is None else round(base.length_m / 1000, 1),
        },
        "alternatives": [_route(route, base, timezone) for route in others],
        "later": [
            {
                "minutesAhead": item.minutes_ahead,
                "available": item.route is not None,
                **(
                    {}
                    if item.route is None
                    else {
                        "departure": _clock(item.route.departure, timezone),
                        "minutes": _minutes(item.route.seconds),
                        "arrival": _clock(item.route.arrival, timezone),
                        "sooner": _minutes(
                            int((base.arrival - item.route.arrival).total_seconds())
                        ),
                        "sameRoads": item.route.road_numbers == base.road_numbers
                        and item.route.length_m == base.length_m,
                    }
                ),
            }
            for item in estimate.later
        ],
        "advice": {
            "action": advice.action,
            "option": option,
            "latestArrival": None
            if latest_arrival is None
            else _clock(latest_arrival, timezone),
            "lateBySeconds": advice.late_by_seconds,
            "cause": {
                "status": cause.status,
                "reported": [list(item) for item in cause.reported],
                "possible": [list(item) for item in cause.possible],
                "unconfirmed": cause.unconfirmed,
            },
        },
        "problems": len(estimate.problems),
    }
    if origin is not None:
        drawn = _drawing([base, *others], origin)
        block["map"] = {
            "routes": [
                {"role": "mine" if i == 0 else "alternative", "path": path}
                for i, path in enumerate(drawn)
            ],
            "situations": _situations(found, origin) if found is not None else [],
        }
        if tiles is not None:
            _add_base(block["map"], drawn, origin, tiles, retrieved_at, block)
    block["events"] = _events(found)
    return block


# The route panel of the studio (js/map.js): the drawing is fitted into this many
# pixels, so the base map is cut to exactly what the panel can show.
PANEL_WIDTH, PANEL_HEIGHT, PANEL_PAD = 640.0, 760.0, 96.0
MIN_SPAN_M = 200.0


def _add_base(
    drawing: Block,
    drawn: Sequence[Sequence[Sequence[int]]],
    origin: Point,
    tiles: pdok_brt.TileStore,
    retrieved_at: datetime,
    block: Block,
) -> None:
    """Put the shared base map of the visible panel in `drawing["base"]`.

    The panel fits the routes with the same scale as `js/map.js`, so the visible
    rectangle follows from the routes' extent. Labels keep clear of the routes and
    their end points. A failure leaves the route without a base map and names the
    reason.
    """
    xs = [x for line in drawn for x, _ in line]
    ys = [y for line in drawn for _, y in line]
    if not xs:
        return
    span_x = max(max(xs) - min(xs), MIN_SPAN_M)
    span_y = max(max(ys) - min(ys), MIN_SPAN_M)
    scale = min(
        (PANEL_WIDTH - 2 * PANEL_PAD) / span_x, (PANEL_HEIGHT - 2 * PANEL_PAD) / span_y
    )
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    half_w = PANEL_WIDTH / 2 / scale / 1000.0 * 1.03
    half_h = PANEL_HEIGHT / 2 / scale / 1000.0 * 1.03
    viewport = Viewport(
        origin,
        cx / 1000.0 - half_w,
        cy / 1000.0 - half_h,
        cx / 1000.0 + half_w,
        cy / 1000.0 + half_h,
    )
    clear: list[tuple[float, float]] = []
    for line in drawn:
        for (x0, y0), (x1, y1) in zip(line, line[1:], strict=False):
            steps = max(1, int(math.hypot(x1 - x0, y1 - y0) / 1000.0))
            clear += [
                (
                    (x0 + (x1 - x0) * i / steps) / 1000.0,
                    (y0 + (y1 - y0) * i / steps) / 1000.0,
                )
                for i in range(steps)
            ]
        if line:
            clear.append((line[-1][0] / 1000.0, line[-1][1] / 1000.0))
    try:
        drawing["base"] = pdok_brt.view(
            tiles, viewport, retrieved_at.isoformat(), keep_clear=clear
        )
    except pdok_brt.BasemapUnavailable as error:
        block["mapProblem"] = error.reason


def _events(found: EventsOnRoute | None) -> Block:
    if found is None:
        return {"state": "unavailable"}
    return {
        "state": "available",
        "confirmed": [
            {
                "kinds": list(item.kinds),
                "queueM": item.queue_m,
                "until": None if item.end is None else item.end.isoformat(),
            }
            for item in found.confirmed
        ],
        "unconfirmed": len(found.unconfirmed),
        "oppositeDirection": found.opposite_direction,
    }


def _situations(found: EventsOnRoute, origin: Point) -> list[Block]:
    """Where the reported situations touch the route, in the same local metres."""
    result = []
    for item in found.confirmed:
        if item.at is not None:
            east, north = plane(item.at, origin)
            result.append(
                {"kinds": list(item.kinds), "at": [round(east), round(north)]}
            )
    return result


# -- the bounded request set -------------------------------------------------------


@dataclass(frozen=True)
class Collected:
    block: Block | None
    problems: tuple[str, ...]  # fixed phrases, never provider text


def refresh(
    commute: Commute,
    key: str,
    *,
    later_minutes: Sequence[int],
    arrive_by: str | None,
    now: datetime,
    opener: Callable[..., Any] | None = None,
    ndw_opener: Callable[..., Any] | None = None,
    tiles: pdok_brt.TileStore | None = None,
) -> Collected:
    """One explicit request set: HERE (at most four requests) and one NDW download."""
    timezone = ZoneInfo(commute.timezone)
    local = now.astimezone(timezone)
    latest = parse_arrive_by(arrive_by, local) if arrive_by else None
    estimate = here_routing.estimate(
        commute, key, later_minutes=list(later_minutes), now=now, opener=opener
    )
    route = estimate.pinned
    found: EventsOnRoute | None = None
    problems: list[str] = []
    if route is not None and route.path:
        try:
            found = events_on_route(route, fetch_situations(ndw_opener))
        except (OSError, SituationsUnavailable):
            problems.append("the traffic events are unavailable")
    if estimate.problems:
        problems.append(f"{len(estimate.problems)} route estimate(s) unavailable")
    advice = advise(estimate, events=found, latest_arrival=latest)
    block = build(
        estimate,
        advice,
        found,
        retrieved_at=local,
        timezone=timezone,
        latest_arrival=latest,
        tiles=tiles,
    )
    if block is None:
        problems.append("no route estimate")
    return Collected(block, tuple(problems))
