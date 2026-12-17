"""Build small fictional NDW "Actueel beeld" documents for tests."""

import itertools

NAMESPACES = (
    'xmlns:mc="http://datex2.eu/schema/3/messageContainer" '
    'xmlns:sit="http://datex2.eu/schema/3/situation" '
    'xmlns:com="http://datex2.eu/schema/3/common" '
    'xmlns:loc="http://datex2.eu/schema/3/locationReferencing" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
)


def point(lat: float, lon: float, bearing: float | None = None) -> str:
    facing = "" if bearing is None else f"<loc:bearing>{bearing}</loc:bearing>"
    return (
        f"<sit:locationReference><loc:pointByCoordinates>{facing}"
        f"<loc:pointCoordinates><loc:latitude>{lat}</loc:latitude>"
        f"<loc:longitude>{lon}</loc:longitude></loc:pointCoordinates>"
        "</loc:pointByCoordinates></sit:locationReference>"
    )


def line(points: list[tuple[float, float]]) -> str:
    values = " ".join(f"{lat} {lon}" for lat, lon in points)
    return f"<sit:locationReference><loc:posList>{values}</loc:posList></sit:locationReference>"


_counter = itertools.count(1)


def record(
    kind: str,
    where: str,
    *,
    start: str | None = "2026-12-17T06:30:00.123456789Z",
    end: str | None = None,
    probability: str = "certain",
    extra: str = "",
    situation: str | None = None,
) -> str:
    begin = f"<com:overallStartTime>{start}</com:overallStartTime>" if start else ""
    finish = f"<com:overallEndTime>{end}</com:overallEndTime>" if end else ""
    return (
        f'<sit:situation id="{situation or f"s{next(_counter)}"}">'
        f'<sit:situationRecord xsi:type="sit:{kind}" id="r">'
        "<sit:situationRecordVersionTime>2026-12-17T06:55:00.5Z</sit:situationRecordVersionTime>"
        f"<sit:probabilityOfOccurrence>{probability}</sit:probabilityOfOccurrence>"
        f"<sit:validity><com:validityTimeSpecification>{begin}{finish}"
        f"</com:validityTimeSpecification></sit:validity>{where}{extra}"
        "</sit:situationRecord></sit:situation>"
    )


def document(*records: str) -> bytes:
    body = "".join(records)
    return (
        f'<?xml version="1.0"?><mc:messageContainer {NAMESPACES}>'
        f'<mc:payload xsi:type="sit:SituationPublication">{body}</mc:payload>'
        "</mc:messageContainer>"
    ).encode()
