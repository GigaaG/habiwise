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
import os
import sys
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from habiwise import local_credentials
from habiwise.commute import Commute, load_commute
from habiwise.geometry import Point, angle_between, heading, nearest_on_route, plane
from habiwise.here_routing import (
    API_KEY_ENV,
    MAX_REQUESTS,
    ROUTER,
    TRAFFIC,
    Budget,
    Step,
    decode_polyline,
    encode_polyline,
    send,
)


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
            distance, _segment, route_heading = nearest_on_route(route, vertex)
            if best is None or distance < best[0]:
                event_heading = bearing
                if event_heading is None and len(vertices) > 1:
                    other = vertices[min(number + 1, len(vertices) - 1)]
                    base = vertex if other != vertex else vertices[number - 1]
                    dx, dy = (
                        plane(other, base) if other != vertex else plane(vertex, base)
                    )
                    event_heading = heading(dx, dy) if (dx or dy) else None
                best = (distance, number, route_heading, event_heading)
        if best is None or best[0] > parallel:
            continue
        distance, _n, route_heading, event_heading = best
        if distance > near:
            klass = "near-miss-within-150m"
        elif event_heading is None:
            klass = "on-route-direction-unknown"
        else:
            diff = angle_between(route_heading, event_heading)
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
