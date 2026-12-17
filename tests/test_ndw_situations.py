"""NDW adapter: neutral events from a fictional feed, robust against bad input."""

import gzip
import io
from datetime import UTC, datetime
from email.message import Message
from typing import Any
from urllib.error import HTTPError

import pytest
from _ndw_support import document, line, point, record

from habiwise import ndw_situations
from habiwise.ndw_situations import SituationsUnavailable, parse_situations

HERE = (52.0, 5.0)


def only(xml: bytes) -> Any:
    events = parse_situations(xml)
    assert len(events) == 1
    return events[0]


@pytest.mark.parametrize(
    ("kind", "extra", "expected"),
    [
        ("AbnormalTraffic", "", "jam"),
        ("Accident", "", "accident"),
        ("VehicleObstruction", "", "obstruction"),
        ("GeneralObstruction", "", "obstruction"),
        ("SpeedManagement", "", "speed_limit"),
        ("MaintenanceWorks", "", "roadwork"),
        (
            "RoadOrCarriagewayOrLaneManagement",
            "<sit:roadOrCarriagewayOrLaneManagementType>roadClosed</sit:roadOrCarriagewayOrLaneManagementType>",
            "closure",
        ),
        (
            "RoadOrCarriagewayOrLaneManagement",
            "<sit:roadOrCarriagewayOrLaneManagementType>carriagewayClosures</sit:roadOrCarriagewayOrLaneManagementType>",
            "closure",
        ),
        (
            "RoadOrCarriagewayOrLaneManagement",
            "<sit:roadOrCarriagewayOrLaneManagementType>laneClosures</sit:roadOrCarriagewayOrLaneManagementType>",
            "lane_restriction",
        ),
        (
            "RoadOrCarriagewayOrLaneManagement",
            "<sit:roadOrCarriagewayOrLaneManagementType>other</sit:roadOrCarriagewayOrLaneManagementType>",
            "lane_restriction",
        ),
    ],
)
def test_record_types_map_to_neutral_kinds(
    kind: str, extra: str, expected: str
) -> None:
    assert only(document(record(kind, point(*HERE), extra=extra))).kind == expected


@pytest.mark.parametrize(
    "skipped",
    [
        record("ReroutingManagement", point(*HERE)),
        record("GeneralNetworkManagement", point(*HERE)),
        record("AbnormalTraffic", point(*HERE), probability="probable"),
        record(
            "RoadOrCarriagewayOrLaneManagement",
            point(*HERE),
            extra="<sit:roadOrCarriagewayOrLaneManagementType>hardShoulderRunningInOperation</sit:roadOrCarriagewayOrLaneManagementType>",
        ),
        record("Accident", ""),  # no location
        record(
            "Accident",
            "<sit:locationReference><loc:posList>1 2</loc:posList></sit:locationReference>",
        ),
        record("Accident", point(0, 0).replace("0</loc:latitude>", "x</loc:latitude>")),
    ],
)
def test_other_records_are_not_events(skipped: str) -> None:
    assert (
        parse_situations(document(skipped, record("Accident", point(*HERE)))).__len__()
        == 1
    )


def test_geometry_validity_and_details_are_read() -> None:
    extra = "<sit:queueLength>2600</sit:queueLength>"
    jam = only(
        document(
            record(
                "AbnormalTraffic",
                line([(52.0, 5.0), (52.001, 5.001)]),
                end="2026-12-17T09:00:00Z",
                extra=extra,
            )
        )
    )
    assert jam.vertices == ((52.0, 5.0), (52.001, 5.001)) and jam.bearing is None
    assert jam.queue_m == 2600
    assert jam.start == datetime(2026, 12, 17, 6, 30, 0, 123456, tzinfo=UTC)
    assert jam.end == datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
    assert jam.updated == datetime(2026, 12, 17, 6, 55, 0, 500000, tzinfo=UTC)
    crash = only(
        document(
            record("Accident", point(*HERE, bearing=78), start=None, situation="x1")
        )
    )
    assert (crash.bearing, crash.start, crash.end) == (78.0, None, None)
    assert crash.situation == "x1"


def test_a_record_with_two_geometries_gives_two_events() -> None:
    both = point(*HERE, bearing=10) + line([(52.0, 5.0), (52.1, 5.1)])
    assert len(parse_situations(document(record("Accident", both)))) == 2


def test_compressed_and_plain_documents_agree() -> None:
    xml = document(record("Accident", point(*HERE)))
    assert parse_situations(gzip.compress(xml)) == parse_situations(xml)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"not xml",
        b"\x1f\x8b broken gzip",
        b"<?xml version='1.0'?><other/>",
        b'<!DOCTYPE x [<!ENTITY a "b">]><mc:messageContainer xmlns:mc="m"/>',
    ],
)
def test_unusable_documents_raise_without_provider_text(data: bytes) -> None:
    with pytest.raises(SituationsUnavailable) as error:
        parse_situations(data)
    assert str(error.value) == ""


class Download(io.BytesIO):
    def __init__(self, data: bytes, status: int = 200) -> None:
        super().__init__(data)
        self.status = status

    def __enter__(self) -> "Download":
        return self


def test_fetch_downloads_once_and_parses() -> None:
    requested: list[Any] = []

    def opener(request: Any, timeout: float) -> Any:
        requested.append(request)
        return Download(gzip.compress(document(record("Accident", point(*HERE)))))

    assert len(ndw_situations.fetch_situations(opener)) == 1
    assert [r.full_url for r in requested] == [ndw_situations.FEED_URL]


@pytest.mark.parametrize(
    "failure",
    [
        OSError("down"),
        HTTPError(
            "https://x.invalid/", 503, "Unavailable", Message(), io.BytesIO(b"secret")
        ),
    ],
)
def test_fetch_failures_carry_no_detail(failure: Exception) -> None:
    def opener(request: Any, timeout: float) -> Any:
        raise failure

    with pytest.raises(SituationsUnavailable) as error:
        ndw_situations.fetch_situations(opener)
    assert str(error.value) == ""


def test_fetch_refuses_an_oversized_or_unsuccessful_download(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ndw_situations, "_MAX_DOWNLOAD", 10)
    with pytest.raises(SituationsUnavailable):
        ndw_situations.fetch_situations(lambda request, timeout: Download(b"x" * 11))
    with pytest.raises(SituationsUnavailable):
        ndw_situations.fetch_situations(
            lambda request, timeout: Download(b"x", status=204)
        )
