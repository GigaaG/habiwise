"""NDW "Actueel beeld" adapter: neutral traffic events from the open DATEX II v3 feed.

The feed (https://opendata.ndw.nu/actueel_beeld.xml.gz, CC0) is one national file
regenerated every minute. NDW offers no regional filter, so callers download it
once on demand and filter locally. Nothing is cached or stored here. See
docs/integrations/ndw-traffic.md for the field analysis.

Only records that are certain and have a known kind and a location become events:

* jam: `AbnormalTraffic` (queue length when given);
* accident: `Accident`;
* obstruction: `VehicleObstruction` and `GeneralObstruction`;
* closure: road or carriageway closed; lane_restriction: lane closures, deviations,
  narrow lanes and unspecified measures; speed_limit: `SpeedManagement`;
* roadwork: `MaintenanceWorks`.

Rerouting and general network measures, hard-shoulder running and "use specified
lanes" notices are not events. How NDW's `other` lane measure should be read is an
assumption (lane restriction).
"""

import gzip
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from http.client import HTTPException
from io import BytesIO
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, build_opener

from habiwise._provider_http import NoRedirects
from habiwise.commute import EventKind, TrafficEvent
from habiwise.geometry import Point

FEED_URL = "https://opendata.ndw.nu/actueel_beeld.xml.gz"

_TIMEOUT = 20
_MAX_DOWNLOAD = 10 * 1024 * 1024  # the feed is about 230 KB compressed
_MAX_XML = 64 * 1024 * 1024  # and about 2.7 MB uncompressed

_S = "{http://datex2.eu/schema/3/situation}"
_C = "{http://datex2.eu/schema/3/common}"
_L = "{http://datex2.eu/schema/3/locationReferencing}"
_XSI = "{http://www.w3.org/2001/XMLSchema-instance}type"

_SIMPLE: dict[str, EventKind] = {
    "AbnormalTraffic": "jam",
    "Accident": "accident",
    "VehicleObstruction": "obstruction",
    "GeneralObstruction": "obstruction",
    "SpeedManagement": "speed_limit",
    "MaintenanceWorks": "roadwork",
}
_CLOSED = {"roadClosed", "carriagewayClosures"}
_NOT_A_RESTRICTION = {
    "hardShoulderRunningInOperation",
    "useOfSpecifiedLanesOrCarriagewaysAllowed",
    "useSpecifiedLanesOrCarriageways",
}


class SituationsUnavailable(Exception):
    """The feed could not be downloaded or read. Carries no provider text."""


def _time(text: str | None) -> datetime | None:
    """Parse an ISO time with a zone; DATEX times carry nanoseconds."""
    if not text:
        return None
    match = re.fullmatch(r"(.*?\.\d{1,6})\d*(Z|[+-]\d\d:\d\d)?", text.strip())
    cleaned = f"{match.group(1)}{match.group(2) or ''}" if match else text.strip()
    try:
        value = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _kind(record: ET.Element) -> EventKind | None:
    name = str(record.get(_XSI)).removeprefix("sit:")
    if name == "RoadOrCarriagewayOrLaneManagement":
        measure = record.findtext(_S + "roadOrCarriagewayOrLaneManagementType")
        if measure in _NOT_A_RESTRICTION:
            return None
        return "closure" if measure in _CLOSED else "lane_restriction"
    return _SIMPLE.get(name)


def _geometries(record: ET.Element) -> Iterator[tuple[tuple[Point, ...], float | None]]:
    for point in record.iter(_L + "pointByCoordinates"):
        lat = point.findtext(f"{_L}pointCoordinates/{_L}latitude")
        lon = point.findtext(f"{_L}pointCoordinates/{_L}longitude")
        bearing = point.findtext(_L + "bearing")
        try:
            if lat and lon:
                yield ((float(lat), float(lon)),), float(bearing) if bearing else None
        except ValueError:
            continue
    for line in record.iter(_L + "posList"):
        try:
            values = [float(v) for v in (line.text or "").split()]
        except ValueError:
            continue
        if len(values) >= 4:
            yield tuple(zip(values[0::2], values[1::2], strict=False)), None


def _situation_events(situation: ET.Element) -> Iterator[TrafficEvent]:
    for record in situation.findall(_S + "situationRecord"):
        kind = _kind(record)
        if kind is None or record.findtext(_S + "probabilityOfOccurrence") != "certain":
            continue
        spec = f"{_S}validity/{_C}validityTimeSpecification"
        queue = record.findtext(_S + "queueLength")
        for vertices, bearing in _geometries(record):
            yield TrafficEvent(
                kind=kind,
                vertices=vertices,
                bearing=bearing,
                start=_time(record.findtext(f"{spec}/{_C}overallStartTime")),
                end=_time(record.findtext(f"{spec}/{_C}overallEndTime")),
                updated=_time(record.findtext(_S + "situationRecordVersionTime")),
                queue_m=int(float(queue))
                if queue and re.fullmatch(r"\d+(\.\d+)?", queue)
                else None,
                situation=situation.get("id"),
            )


def parse_situations(data: bytes) -> list[TrafficEvent]:
    """Parse the feed (gzip or plain XML). Raises `SituationsUnavailable` when unusable."""
    try:
        if data[:2] == b"\x1f\x8b":
            data = gzip.GzipFile(fileobj=BytesIO(data)).read(_MAX_XML + 1)
        if len(data) > _MAX_XML or b"<!DOCTYPE" in data[:4096]:
            raise SituationsUnavailable
        root = ET.fromstring(data)  # noqa: S314 - size capped, DTDs refused above
    except (OSError, EOFError, ET.ParseError):
        raise SituationsUnavailable from None
    if not root.tag.endswith("}messageContainer"):
        raise SituationsUnavailable
    events: list[TrafficEvent] = []
    for situation in root.iter(_S + "situation"):
        events.extend(_situation_events(situation))
    return events


def fetch_situations(opener: Callable[..., Any] | None = None) -> list[TrafficEvent]:
    """Download the national feed once and parse it. One request, no retries."""
    request = Request(
        FEED_URL,
        headers={"Accept-Encoding": "identity", "User-Agent": "habiwise"},
    )
    open_url = opener or build_opener(NoRedirects()).open
    try:
        with open_url(request, timeout=_TIMEOUT) as response:
            status, data = response.status, response.read(_MAX_DOWNLOAD + 1)
    except HTTPError as error:
        error.close()
        raise SituationsUnavailable from None
    except (OSError, HTTPException):
        raise SituationsUnavailable from None
    if status != 200 or len(data) > _MAX_DOWNLOAD:
        raise SituationsUnavailable
    return parse_situations(data)
