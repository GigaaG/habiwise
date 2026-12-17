"""Task 028B: bounded, read-only discovery of HERE Routing API v8 for the commute.

A maintainer smoke test, not a production adapter. It sends at most four HERE
requests per explicit `--live` run, never retries, and never prints or stores the
API key or your origin, destination and waypoints. Without `--live` it only
prints the plan (no network, no key needed).

    uv run python scripts/here_routing_discovery.py --commute commute.local.toml
    uv run python scripts/here_routing_discovery.py --commute commute.local.toml --live

The key is read like the other providers: `HABIWISE_HERE_API_KEY` from the
environment or the private credential file (`HABIWISE_CREDENTIALS_FILE`, the
`--credentials` option, or `.local.env` in the working directory).
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import re
import sys
import tomllib
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, build_opener
from zoneinfo import ZoneInfo

from habiwise import local_credentials
from habiwise._provider_http import NoRedirects

API_KEY_ENV = "HABIWISE_HERE_API_KEY"
MAX_REQUESTS = 4
ROUTER = "https://router.hereapi.com/v8/routes"
TRAFFIC = "https://data.traffic.hereapi.com/v7/incidents"
_TIMEOUT = 20
_MAX_BYTES = 8 * 1024 * 1024
_COORDINATE = re.compile(r"(-?\d{1,2}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)")
_SAFE = ",!;=:"  # structural characters of waypoints and the corridor filter

_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
_INDEX = {char: number for number, char in enumerate(_ALPHABET)}

Point = tuple[float, float]  # latitude, longitude


# -- flexible polyline (documented encoding, used by routes and corridor filters) --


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


# -- geometry on a local flat plane (metres): enough for a few hundred metres --


def _plane(point: Point, origin: Point) -> tuple[float, float]:
    return (
        (point[1] - origin[1]) * math.cos(math.radians(origin[0])) * 111_320.0,
        (point[0] - origin[0]) * 110_540.0,
    )


def _heading(dx: float, dy: float) -> float:
    return math.degrees(math.atan2(dx, dy)) % 360.0


def angle_between(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def nearest_on_route(route: Sequence[Point], point: Point) -> tuple[float, int, float]:
    """Return (distance m, segment index, route heading in degrees) to a polyline."""
    best = (math.inf, 0, 0.0)
    for index in range(len(route) - 1):
        ax, ay = _plane(route[index], point)
        bx, by = _plane(route[index + 1], point)
        dx, dy = bx - ax, by - ay
        length2 = dx * dx + dy * dy
        t = 0.0 if length2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / length2))
        distance = math.hypot(ax + t * dx, ay + t * dy)
        if distance < best[0]:
            best = (distance, index, _heading(dx, dy))
    return best


# -- commute file and requests --


@dataclass(frozen=True)
class Commute:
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


@dataclass(frozen=True)
class Step:
    name: str
    base: str
    params: tuple[tuple[str, str], ...]


def plan_steps(commute: Commute, now: datetime) -> list[Step]:
    """The four requests of a run. The count is fixed here and enforced when sending."""
    zone = ZoneInfo(commute.timezone)
    local = now.astimezone(zone).replace(microsecond=0)

    def departure(minutes: int) -> str:
        return (local + timedelta(minutes=minutes)).isoformat()

    def route(
        departs: int, *, via: bool = False, alternatives: int = 0, detail: bool
    ) -> tuple[tuple[str, str], ...]:
        params = [
            ("transportMode", "car"),
            ("origin", commute.origin),
            ("destination", commute.destination),
            ("departureTime", departure(departs)),
            (
                "return",
                "summary,typicalDuration"
                + (",polyline,routeLabels,incidents" if detail else ""),
            ),
        ]
        if via:
            params += [("via", f"{point}!passThrough=true") for point in commute.via]
        if alternatives:
            params.append(("alternatives", str(alternatives)))
        if detail:
            params.append(("spans", "names,routeNumbers,length,dynamicSpeedInfo"))
        return tuple(params)

    steps = [
        Step("now-with-alternatives", ROUTER, route(0, alternatives=2, detail=True)),
        Step("departure-plus-30", ROUTER, route(30, detail=False)),
        Step("departure-plus-60", ROUTER, route(60, detail=False)),
    ]
    if commute.via:
        steps.append(Step("now-via-waypoints", ROUTER, route(0, via=True, detail=True)))
    else:
        steps.append(Step("traffic-corridor-incidents", TRAFFIC, ()))  # needs request 1
    return steps


def describe(step: Step) -> str:
    """A plan line without coordinates or the key."""
    hidden = {"origin", "destination", "via"}
    shown = " ".join(f"{k}={v}" for k, v in step.params if k not in hidden)
    waypoints = sum(1 for k, _ in step.params if k == "via")
    return f"{step.name}: {step.base} {shown} [via waypoints: {waypoints}]".strip()


# -- transport --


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


def send(
    step: Step,
    key: str,
    budget: Budget,
    opener: Callable[..., Any] | None = None,
) -> Reply:
    """Send one request once. The URL, which carries the key, never leaves this function."""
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
    except OSError:
        return Reply(0, None, {}, 0, "The request failed before a response arrived.")
    kept = {k.lower(): v for k, v in headers.items() if _KEEP_HEADERS.search(k)}
    if headers.get("Content-Encoding") == "gzip":
        raw = gzip.decompress(raw)
    size = len(raw)
    try:
        body = json.loads(raw) if size <= _MAX_BYTES else None
    except ValueError:
        body = None
    # Provider error titles and messages are never shown: they may echo request values.
    error_text = f"HTTP {status}" if status != 200 else None
    return Reply(status, body, kept, size, error_text)


# -- summarising responses --


def _span_ranges(section: dict[str, Any]) -> Iterator[tuple[int, int, dict[str, Any]]]:
    spans = section.get("spans") or []
    count = len(decode_polyline(section["polyline"])) if section.get("polyline") else 0
    for number, span in enumerate(spans):
        end = (
            spans[number + 1].get("offset", count) if number + 1 < len(spans) else count
        )
        yield span.get("offset", 0), end, span


def _total(sections: Sequence[dict[str, Any]], field: str) -> int | None:
    """Sum a section summary field; None (unavailable) when any section lacks it."""
    total = 0.0
    for section in sections:
        value = (section.get("summary") or {}).get(field)
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        total += value
    return int(total) if sections else None


def _difference(a: int | None, b: int | None) -> int | None:
    return None if a is None or b is None else a - b


def usable_routes(body: Any) -> bool:
    """A route response is usable when every route has sections with a duration."""
    routes = body.get("routes") if isinstance(body, dict) else None
    return (
        isinstance(routes, list)
        and bool(routes)
        and all(
            isinstance(route, dict)
            and isinstance(route.get("sections"), list)
            and all(isinstance(section, dict) for section in route["sections"])
            and summarise_route(route)["seconds"]["duration"] is not None
            for route in routes
        )
    )


def _show(value: int | None, unit: str) -> str:
    return "unavailable" if value is None else f"{value} {unit}"


def summarise_route(route: dict[str, Any]) -> dict[str, Any]:
    """Durations, roads and congestion of one route, without any coordinates."""
    sections = route.get("sections", [])
    totals = {
        field: _total(sections, field)
        for field in ("duration", "baseDuration", "typicalDuration", "length")
    }
    numbers: dict[str, dict[str, int]] = {}
    names: dict[str, int] = {}
    jam_spans = []
    points = 0
    for section in sections:
        if section.get("polyline"):
            points += len(decode_polyline(section["polyline"]))
        for _start, _end, span in _span_ranges(section):
            length = int(span.get("length", 0))
            for item in span.get("routeNumbers", []):
                bucket = numbers.setdefault(item.get("value", "?"), {})
                direction = str(item.get("direction", "none"))
                bucket[direction] = bucket.get(direction, 0) + length
            for item in span.get("names", []):
                names[item.get("value", "?")] = (
                    names.get(item.get("value", "?"), 0) + length
                )
            speed = span.get("dynamicSpeedInfo") or {}
            if speed.get("jamFactor") is not None:
                jam_spans.append((float(speed["jamFactor"]), length))
    incidents = [
        {"type": item.get("type"), "criticality": item.get("criticality")}
        for section in sections
        for item in section.get("incidents", [])
    ]
    return {
        "sections": len(sections),
        "seconds": totals,
        "trafficDelaySeconds": _difference(totals["duration"], totals["baseDuration"]),
        "versusTypicalSeconds": _difference(
            totals["duration"], totals["typicalDuration"]
        ),
        "polylinePoints": points,
        "labels": [
            label.get("name", {}).get("value") for label in route.get("routeLabels", [])
        ],
        "roadNumbersMetres": numbers,
        "roadNamesMetres": dict(sorted(names.items(), key=lambda kv: -kv[1])[:8]),
        "spansWithJamFactor": len(jam_spans),
        "metresWithJamFactorAtLeast4": sum(
            length for jam, length in jam_spans if jam >= 4
        ),
        "incidents": incidents,
    }


def summarise_traffic(body: Any) -> dict[str, Any]:
    results = body.get("results", []) if isinstance(body, dict) else []
    kinds: dict[str, int] = {}
    for item in results:
        detail = item.get("incidentDetails", {})
        key = f"{detail.get('type')}/{detail.get('criticality')}"
        kinds[key] = kinds.get(key, 0) + 1
    return {"incidents": len(results), "byTypeAndCriticality": kinds}


# -- optional correlation with an NDW snapshot --

_S = "{http://datex2.eu/schema/3/situation}"
_L = "{http://datex2.eu/schema/3/locationReferencing}"
_XSI = "{http://www.w3.org/2001/XMLSchema-instance}type"


def ndw_geometries(path: Path) -> Iterator[tuple[str, list[Point], float | None]]:
    """Yield (record type, vertices, bearing for point events) of an NDW snapshot."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as handle:
        root = ET.parse(handle).getroot()
    for record in root.iter(_S + "situationRecord"):
        kind = str(record.get(_XSI)).removeprefix("sit:")
        for point in record.iter(_L + "pointByCoordinates"):
            lat = point.findtext(f"{_L}pointCoordinates/{_L}latitude")
            lon = point.findtext(f"{_L}pointCoordinates/{_L}longitude")
            bearing = point.findtext(_L + "bearing")
            if lat and lon:
                yield (
                    kind,
                    [(float(lat), float(lon))],
                    float(bearing) if bearing else None,
                )
        for line in record.iter(_L + "posList"):
            values = [float(v) for v in (line.text or "").split()]
            if len(values) >= 4:
                yield kind, list(zip(values[0::2], values[1::2], strict=False)), None


def correlate(
    route: Sequence[Point],
    events: Iterator[tuple[str, list[Point], float | None]],
    near: float = 40.0,
    parallel: float = 150.0,
) -> dict[str, Any]:
    """Match NDW events to a route by distance and direction (anonymous counts)."""
    result: dict[str, dict[str, int]] = {}
    for kind, vertices, bearing in events:
        best: tuple[float, int, float, float | None] | None = None
        for number, vertex in enumerate(vertices):
            distance, _segment, heading = nearest_on_route(route, vertex)
            if best is None or distance < best[0]:
                event_heading = bearing
                if event_heading is None and len(vertices) > 1:
                    other = vertices[min(number + 1, len(vertices) - 1)]
                    base = vertex if other != vertex else vertices[number - 1]
                    dx, dy = (
                        _plane(other, base) if other != vertex else _plane(vertex, base)
                    )
                    event_heading = _heading(dx, dy) if (dx or dy) else None
                best = (distance, number, heading, event_heading)
        if best is None or best[0] > parallel:
            continue
        distance, _n, heading, event_heading = best
        if distance > near:
            klass = "near-miss-within-150m"
        elif event_heading is None:
            klass = "on-route-direction-unknown"
        else:
            diff = angle_between(heading, event_heading)
            klass = (
                "on-route-same-direction"
                if diff < 45
                else (
                    "on-route-opposite-direction"
                    if diff > 135
                    else "on-route-other-angle"
                )
            )
        bucket = result.setdefault(kind, {})
        bucket[klass] = bucket.get(klass, 0) + 1
    return result


# -- command line --


def main(argv: Sequence[str] | None = None, *, now: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0] if __doc__ else None
    )
    parser.add_argument(
        "--commute", required=True, type=Path, help="private commute TOML file"
    )
    parser.add_argument(
        "--live", action="store_true", help="send the requests (up to four)"
    )
    parser.add_argument(
        "--credentials", type=Path, help="credential file (default .local.env)"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("here-discovery.local.json"),
        help="private detail file (default here-discovery.local.json)",
    )
    parser.add_argument(
        "--ndw", type=Path, help="NDW actueel_beeld snapshot to correlate with"
    )
    args = parser.parse_args(argv)
    try:
        commute = load_commute(args.commute)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    steps = plan_steps(commute, now or datetime.now().astimezone())
    print(f"Plan: {len(steps)} request(s), at most {MAX_REQUESTS}, no retries.")
    for step in steps:
        print(" -", describe(step))
    if not args.live:
        print("Dry run: nothing was sent. Add --live to send the requests.")
        return 0
    try:
        local_credentials.load_environment([API_KEY_ENV], args.credentials)
    except local_credentials.CredentialFileError as error:
        print(error, file=sys.stderr)
        return 2
    key = os.environ.get(API_KEY_ENV, "")
    if not key:
        print(
            "Set HABIWISE_HERE_API_KEY in the environment or the credential file.",
            file=sys.stderr,
        )
        return 2
    return run(steps, key, args.output, args.ndw)


def run(
    steps: list[Step],
    key: str,
    output: Path,
    ndw: Path | None,
    opener: Callable[..., Any] | None = None,
) -> int:
    budget = Budget()
    detail: dict[str, Any] = {"requests": []}
    shareable: list[str] = []
    first_polyline: list[Point] = []
    first_sections: list[dict[str, Any]] = []
    stop = False
    for step in steps:
        if stop:
            break
        if step.base == TRAFFIC:
            if not first_polyline:
                shareable.append(
                    f"{step.name}: skipped (no route polyline from request 1)"
                )
                continue
            sample = first_polyline[:: max(1, len(first_polyline) // 80)] + [
                first_polyline[-1]
            ]
            params = (
                ("in", f"corridor:{encode_polyline(sample)};r=50"),
                ("locationReferencing", "olr"),
            )
            step = Step(step.name, step.base, params)
        reply = send(step, key, budget, opener)
        entry: dict[str, Any] = {
            "step": step.name,
            "status": reply.status,
            "bytes": reply.size,
            "headers": reply.headers,
        }
        if reply.error:
            entry["error"] = reply.error
            shareable.append(f"{step.name}: {reply.error}; stopping")
            stop = True  # do not spend the rest of the budget after a failure
        elif step.base == TRAFFIC and not (
            isinstance(reply.body, dict) and isinstance(reply.body.get("results"), list)
        ):
            shareable.append(f"{step.name}: unusable response; stopping")
            stop = True
        elif step.base == ROUTER and not usable_routes(reply.body):
            shareable.append(f"{step.name}: unusable route response; stopping")
            stop = True
        elif step.base == TRAFFIC:
            entry["traffic"] = summarise_traffic(reply.body)
            shareable.append(
                f"{step.name}: {entry['traffic']['incidents']} incident(s), {reply.size} bytes"
            )
        else:
            routes = [summarise_route(r) for r in reply.body.get("routes", [])]
            entry["routes"] = routes
            if step.name == "now-with-alternatives" and reply.body.get("routes"):
                best = reply.body["routes"][0]
                first_sections = best.get("sections", [])
                first_polyline = [
                    p
                    for s in first_sections
                    if s.get("polyline")
                    for p in decode_polyline(s["polyline"])
                ]
            for number, route in enumerate(routes):
                seconds = route["seconds"]
                shareable.append(
                    f"{step.name} route {number}: "
                    f"duration {_show(seconds['duration'], 's')}, "
                    f"free-flow {_show(seconds['baseDuration'], 's')}, "
                    f"typical {_show(seconds['typicalDuration'], 's')}, "
                    f"length {_show(seconds['length'], 'm')}, "
                    f"delay {_show(route['trafficDelaySeconds'], 's')}, "
                    f"roads {sorted(route['roadNumbersMetres'])}, incidents {len(route['incidents'])}"
                )
        detail["requests"].append(entry)
    if ndw and first_polyline:
        detail["ndwCorrelation"] = correlate(first_polyline, ndw_geometries(ndw))
        shareable.append(f"ndw correlation: {detail['ndwCorrelation']}")
    detail["requestsSent"] = budget.used
    output.write_text(json.dumps(detail, indent=2, sort_keys=True), encoding="utf-8")
    print(
        f"\nShareable summary (no names, coordinates or key; {budget.used} request(s) sent):"
    )
    for line in shareable:
        print(" -", line)
    print(
        f"\nPrivate detail (road names, headers): {output}  - do not commit or paste it."
    )
    return 0 if budget.used and not stop else 1


if __name__ == "__main__":
    raise SystemExit(main())
