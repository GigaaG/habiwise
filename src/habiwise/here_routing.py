"""HERE Routing API v8 adapter: neutral commute route estimates on demand.

Vendor details stay here: request parameters, the flexible polyline encoding and
the response layout. Callers get `commute.Route` objects and `None` for what HERE
did not return. Every call is an explicit, bounded set of requests:

* at most `MAX_REQUESTS` per call, enforced by a `Budget`;
* no retries, and the first failure stops the call;
* nothing is cached or stored, because HERE's caching terms are not verified;
* the API key travels in the URL, so URLs, provider messages and exception text
  are never shown. Only `HTTP <status>` reaches the caller.

The format and parameters are documented at https://docs.here.com/routing.
"""

import gzip
import json
import os
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from http.client import HTTPException
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener
from zoneinfo import ZoneInfo

from habiwise import local_credentials
from habiwise._provider_http import NoRedirects
from habiwise.commute import (
    Commute,
    CommuteEstimate,
    LaterDeparture,
    Route,
    RouteKind,
)
from habiwise.geometry import Point

API_KEY_ENV = "HABIWISE_HERE_API_KEY"
MAX_REQUESTS = 4
ROUTER = "https://router.hereapi.com/v8/routes"
TRAFFIC = "https://data.traffic.hereapi.com/v7/incidents"
MAX_LATER_MINUTES = 240

_TIMEOUT = 20
_MAX_BYTES = 8 * 1024 * 1024
_SAFE = ",!;=:"  # structural characters of waypoints and the corridor filter

_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
_INDEX = {char: number for number, char in enumerate(_ALPHABET)}


# -- flexible polyline (documented encoding used by routes and corridor filters) --


def _unsigned_values(text: str) -> Iterator[int]:
    result = shift = 0
    for char in text:
        chunk = _INDEX[char]
        result |= (chunk & 0x1F) << shift
        if chunk & 0x20:
            shift += 5
        else:
            yield result
            result = shift = 0


def decode_polyline(text: str) -> list[Point]:
    """Decode a 2D or 3D flexible polyline into (latitude, longitude) pairs."""
    values = _unsigned_values(text)
    if next(values) != 1:
        raise ValueError("Unsupported polyline version.")
    header = next(values)
    scale = 10 ** (header & 15)
    width = 3 if (header >> 4) & 7 else 2
    points: list[Point] = []
    last = [0] * width
    row: list[int] = []
    for raw in values:
        row.append(~(raw >> 1) if raw & 1 else raw >> 1)
        if len(row) == width:
            last = [a + b for a, b in zip(last, row, strict=True)]
            points.append((last[0] / scale, last[1] / scale))
            row = []
    return points


def encode_polyline(points: Sequence[Point], precision: int = 5) -> str:
    def encode(value: int) -> str:
        out = ""
        while value > 0x1F:
            out += _ALPHABET[(value & 0x1F) | 0x20]
            value >>= 5
        return out + _ALPHABET[value]

    def signed(delta: int) -> int:
        shifted = delta << 1
        return ~shifted if delta < 0 else shifted

    scale = 10**precision
    text = encode(1) + encode(precision)
    last = (0, 0)
    for lat, lon in points:
        current = (round(lat * scale), round(lon * scale))
        text += encode(signed(current[0] - last[0])) + encode(
            signed(current[1] - last[1])
        )
        last = current
    return text


# -- transport --


@dataclass(frozen=True)
class Step:
    name: str
    base: str
    params: tuple[tuple[str, str], ...]


@dataclass
class Reply:
    status: int
    body: Any
    headers: dict[str, str]
    size: int
    error: str | None = None


class Budget:
    def __init__(self, limit: int = MAX_REQUESTS) -> None:
        self.limit, self.used = limit, 0

    def take(self) -> None:
        if self.used >= self.limit:
            raise RuntimeError("The request budget of this run is spent.")
        self.used += 1


_KEEP_HEADERS = re.compile(
    r"cache-control|expires|age|etag|retry-after|ratelimit|rate-limit|transaction|content-encoding",
    re.I,
)


def _unpack(raw: bytes, headers: Any) -> bytes | None:
    """Return the body, decompressed within the size limit, or None when unusable."""
    if len(raw) > _MAX_BYTES:
        return None
    if headers.get("Content-Encoding") == "gzip":
        try:
            raw = gzip.GzipFile(fileobj=BytesIO(raw)).read(_MAX_BYTES + 1)
        except (OSError, EOFError):
            return None
    return None if len(raw) > _MAX_BYTES else raw


def send(
    step: Step,
    key: str,
    budget: Budget,
    opener: Callable[..., Any] | None = None,
) -> Reply:
    """Send one request once. The URL, which carries the key, never leaves here."""
    budget.take()
    query = urlencode([*step.params, ("apiKey", key)], safe=_SAFE)
    request = Request(
        f"{step.base}?{query}",
        headers={
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            "User-Agent": "habiwise",
        },
    )
    open_url = opener or build_opener(NoRedirects()).open
    try:
        with open_url(request, timeout=_TIMEOUT) as response:
            status, raw, headers = (
                response.status,
                response.read(_MAX_BYTES + 1),
                response.headers,
            )
    except HTTPError as error:
        status, raw, headers = error.code, error.read(_MAX_BYTES + 1), error.headers
        error.close()
    except (OSError, HTTPException):
        return Reply(0, None, {}, 0, "The request failed before a response arrived.")
    kept = {k.lower(): v for k, v in headers.items() if _KEEP_HEADERS.search(k)}
    text = _unpack(raw, headers)
    body: Any = None
    if text is not None:
        try:
            body = json.loads(text)
        except ValueError:
            body = None
    # Provider error titles and messages are never shown: they may echo request values.
    error_text = f"HTTP {status}" if status != 200 else None
    return Reply(status, body, kept, len(text or b""), error_text)


def load_api_key(credentials: Path | None = None) -> str:
    """Return the key from the environment or the private credential file, or ''."""
    local_credentials.load_environment([API_KEY_ENV], credentials)
    return os.environ.get(API_KEY_ENV, "")


# -- requests --


def route_params(
    commute: Commute,
    departure: datetime,
    *,
    via: bool,
    alternatives: int = 0,
    detail: bool,
) -> tuple[tuple[str, str], ...]:
    """Query parameters of one route request. `detail` adds geometry and road numbers."""
    params = [
        ("transportMode", "car"),
        ("origin", commute.origin),
        ("destination", commute.destination),
        ("departureTime", departure.isoformat()),
        ("return", "summary,typicalDuration" + (",polyline" if detail else "")),
    ]
    if via:
        params += [("via", f"{point}!passThrough=true") for point in commute.via]
    if alternatives:
        params.append(("alternatives", str(alternatives)))
    if detail:
        params.append(("spans", "routeNumbers"))
    return tuple(params)


# -- response to neutral routes --


def _total(sections: Sequence[dict[str, Any]], field: str) -> int | None:
    """Sum a section summary field; None (unavailable) when any section lacks it."""
    total = 0.0
    for section in sections:
        value = (section.get("summary") or {}).get(field)
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        total += value
    return int(total) if sections else None


def _road_numbers(sections: Sequence[dict[str, Any]]) -> tuple[str, ...]:
    seen: dict[str, None] = {}
    for section in sections:
        for span in section.get("spans") or []:
            for item in span.get("routeNumbers") or []:
                value = item.get("value")
                if isinstance(value, str):
                    seen.setdefault(value)
    return tuple(seen)


def _path(sections: Sequence[dict[str, Any]]) -> tuple[Point, ...]:
    points: list[Point] = []
    for section in sections:
        polyline = section.get("polyline")
        if isinstance(polyline, str):
            try:
                points.extend(decode_polyline(polyline))
            except (ValueError, KeyError, StopIteration):
                return ()  # a broken polyline is no polyline
    return tuple(points)


def parse_route(raw: Any, kind: RouteKind, departure: datetime) -> Route | None:
    """Convert one HERE route to a neutral route, or None when it has no duration."""
    sections = raw.get("sections") if isinstance(raw, dict) else None
    if not isinstance(sections, list) or not all(isinstance(s, dict) for s in sections):
        return None
    seconds = _total(sections, "duration")
    if seconds is None:
        return None
    return Route(
        kind=kind,
        departure=departure,
        seconds=seconds,
        typical_seconds=_total(sections, "typicalDuration"),
        free_flow_seconds=_total(sections, "baseDuration"),
        length_m=_total(sections, "length"),
        road_numbers=_road_numbers(sections),
        path=_path(sections),
    )


def parse_routes(
    body: Any, kinds: Sequence[RouteKind], departure: datetime
) -> list[Route] | None:
    """Neutral routes of a response (first route gets kinds[0], the rest kinds[1]).

    None means the response is unusable: no routes, or one without a duration.
    """
    routes = body.get("routes") if isinstance(body, dict) else None
    if not isinstance(routes, list) or not routes:
        return None
    parsed = [
        parse_route(raw, kinds[0] if number == 0 else kinds[-1], departure)
        for number, raw in enumerate(routes)
    ]
    return None if any(route is None for route in parsed) else [r for r in parsed if r]


# -- the on-demand estimate --


def request_count(commute: Commute, later_minutes: Sequence[int]) -> int:
    return 1 + (1 if commute.via else 0) + len(later_minutes)


def estimate(
    commute: Commute,
    key: str,
    *,
    later_minutes: Sequence[int] = (),
    now: datetime | None = None,
    opener: Callable[..., Any] | None = None,
    limit: int = MAX_REQUESTS,
) -> CommuteEstimate:
    """Estimate the commute now and for optional later departures.

    Sends one request for the fastest route (with two alternatives), one more for
    the preferred route when `via` waypoints are configured, and one per later
    departure along the preferred (else fastest) route. It stops at the first
    failure and never exceeds `limit` requests.
    """
    later = sorted(set(later_minutes))
    if any(not 0 < minutes <= MAX_LATER_MINUTES for minutes in later):
        raise ValueError(
            f"Later departures must be 1 to {MAX_LATER_MINUTES} minutes ahead."
        )
    if request_count(commute, later) > limit:
        raise ValueError(f"This estimate needs more than the {limit} allowed requests.")
    local = (now or datetime.now().astimezone()).astimezone(ZoneInfo(commute.timezone))
    local = local.replace(microsecond=0)
    budget = Budget(limit)
    problems: list[str] = []
    fastest: list[Route] = []
    preferred: Route | None = None
    done: dict[int, Route | None] = {}

    def ask(
        name: str,
        params: tuple[tuple[str, str], ...],
        kinds: Sequence[RouteKind],
        departure: datetime,
    ) -> list[Route] | None:
        reply = send(Step(name, ROUTER, params), key, budget, opener)
        if reply.error:
            problems.append(f"{name}: {reply.error}")
            return None
        routes = parse_routes(reply.body, kinds, departure)
        if routes is None:
            problems.append(f"{name}: unusable route response")
        return routes

    plan: list[tuple[str, Callable[[], bool]]] = []

    def first() -> bool:
        result = ask(
            "fastest",
            route_params(commute, local, via=False, alternatives=2, detail=True),
            ("fastest", "alternative"),
            local,
        )
        fastest.extend(result or [])
        return result is not None

    def second() -> bool:
        nonlocal preferred
        result = ask(
            "preferred",
            route_params(commute, local, via=True, detail=True),
            ("preferred",),
            local,
        )
        preferred = result[0] if result else None
        return result is not None

    plan.append(("fastest", first))
    if commute.via:
        plan.append(("preferred", second))

    def departure_step(minutes: int) -> Callable[[], bool]:
        def run() -> bool:
            when = local + timedelta(minutes=minutes)
            kind: RouteKind = "preferred" if commute.via else "fastest"
            result = ask(
                f"leaving in {minutes} min",
                route_params(commute, when, via=bool(commute.via), detail=False),
                (kind,),
                when,
            )
            done[minutes] = result[0] if result else None
            return result is not None

        return run

    plan.extend((f"later {m}", departure_step(m)) for m in later)
    for _name, step in plan:
        if not step():
            break
    return CommuteEstimate(
        fastest=fastest[0] if fastest else None,
        alternatives=tuple(fastest[1:]),
        preferred=preferred,
        later=tuple(LaterDeparture(m, done.get(m)) for m in later),
        problems=tuple(problems),
        requests_sent=budget.used,
    )
