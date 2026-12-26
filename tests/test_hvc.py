import json
from datetime import UTC, date, datetime
from email.message import Message
from io import BytesIO
from pathlib import Path
from typing import Self
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

import pytest

from habiwise import hvc, waste_calendar
from habiwise.home import DutchAddress, ResolvedAddress
from habiwise.home_cache import save_resolution
from habiwise.waste import WasteCollection

HOME = '[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n'
ADDRESS = '[home.address]\npostal_code = " 1234 zx "\nhouse_number = 27\n'
HVC_ID = "0000000000000001"
MATCH = {
    "bagid": HVC_ID,
    "postal_code": "1234ZX",
    "house_number": 27,
    "house_number_letter": "",
    "house_number_extension": "",
}
REFERENCE = date(2026, 12, 31)
HOME_ADDRESS = DutchAddress("1234ZX", 27)
LOOKUP = "/proxy/api/app/v1/addresses/find"
STREAMS = "/api/waste-streams"
CALENDAR = "/proxy/api/app/v2/waste/pickup/calendar"


class MockResponse(BytesIO):
    status = 200

    def __init__(self, content: bytes, *, length: int | None = None) -> None:
        super().__init__(content)
        self.headers = Message()
        if length is not None:
            self.headers["Content-Length"] = str(length)

    def read(self, size: int | None = -1) -> bytes:
        assert size is not None and 0 < size <= 2 * 1024 * 1024
        return super().read(size)


def mock_hvc(
    monkeypatch: pytest.MonkeyPatch,
    responses: dict[str, object],
) -> list[tuple[str, str]]:
    requests: list[tuple[str, str]] = []

    def open_url(request: Request, *, timeout: float) -> MockResponse:
        assert 0 < timeout <= 10
        parts = urlsplit(request.full_url)
        assert (parts.scheme, parts.netloc) == ("https", "www.hvcgroep.nl")
        assert request.get_header("Authorization") is None
        assert request.get_header("Cookie") is None
        route = parts.path
        if route == LOOKUP:
            assert request.get_method() == "POST"
            assert request.get_header("Content-type") == "application/json"
            assert isinstance(request.data, bytes)
            assert json.loads(request.data) == {
                "postal_code": "1234ZX",
                "house_number": "27",
            }
        else:
            assert request.get_method() == "GET"
            assert request.data is None
        if route == CALENDAR:
            query = parse_qs(parts.query)
            assert query == {"bagid": [HVC_ID], "year": query["year"]}
            route = f"{route}/{query['year'][0]}"
        requests.append((request.get_method(), route))
        reply = responses[route]
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, MockResponse):
            return reply
        return MockResponse(
            reply if isinstance(reply, bytes) else json.dumps(reply).encode()
        )

    monkeypatch.setattr(hvc._OPENER, "open", open_url)
    return requests


def collection(day: str, stream: int) -> dict[str, object]:
    return {"ophaaldatum": day, "afvalstroom_id": stream}


def test_cli_uses_shared_profile_and_prints_collections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "household.local.toml"
    config.write_text(
        HOME + ADDRESS + 'house_letter = "a"\nhouse_number_addition = "biS"\n',
        encoding="utf-8",
    )
    save_resolution(
        config,
        DutchAddress("1234ZX", 27, "a", "biS"),
        ResolvedAddress(
            "PDOK Locatieserver",
            datetime(2026, 12, 30, tzinfo=UTC),
            bag_number_designation_id="0000000000000098",
            bag_addressable_object_id="0000000000000099",
        ),
    )
    exact = MATCH | {"house_number_letter": "a", "house_number_extension": "biS"}
    today = collection("2026-12-31", 2)
    requests = mock_hvc(
        monkeypatch,
        {
            LOOKUP: [
                exact | {"house_number": 28},
                exact | {"postal_code": "1234ZY"},
                exact | {"house_number_letter": "A"},
                exact | {"house_number_extension": "BIS"},
                exact,
            ],
            f"{CALENDAR}/2026": [
                collection("2028-01-03", 2),
                collection("2026-12-30", 2),
                collection("2027-01-01", 8),
                today,
            ],
            f"{CALENDAR}/2027": [today, collection("2026-12-31", 3)],
            STREAMS: {
                "2": {"title": "restafval"},
                "3": {"title": "papier en karton"},
                "#cache": {"max-age": 3600},
            },
        },
    )
    assert waste_calendar.main([str(config)], reference_date=REFERENCE) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.splitlines() == [
        "2026-12-31 (today)  restafval",
        "2026-12-31 (today)  papier en karton",
        "2027-01-01 (tomorrow)  Unknown waste stream (8)",
        "2028-01-03  restafval",
    ]
    assert len(requests) == 4


def test_cli_uses_local_day_to_select_calendar_year(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz: object = None) -> Self:
            assert tz is UTC
            return cls(2026, 12, 31, 23, 30, tzinfo=UTC)

    config = tmp_path / "household.local.toml"
    config.write_text(HOME + ADDRESS, encoding="utf-8")
    monkeypatch.setattr(waste_calendar, "datetime", FixedClock)
    requests = mock_hvc(
        monkeypatch,
        {LOOKUP: [MATCH], f"{CALENDAR}/2027": [], f"{CALENDAR}/2028": []},
    )
    assert waste_calendar.main([str(config)]) == 0
    assert requests == [
        ("POST", LOOKUP),
        ("GET", f"{CALENDAR}/2027"),
        ("GET", f"{CALENDAR}/2028"),
    ]
    assert capsys.readouterr().out == "No upcoming waste collections.\n"


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        ("", "configured Dutch address"),
        (HOME, "configured Dutch address"),
        (
            HOME.replace('"NL"', '"BE"') + '[home.address]\npostal_code = "1000"\n',
            "Dutch address",
        ),
        (HOME + ADDRESS.replace("1234 zx", "private input"), "postal_code"),
    ],
)
def test_cli_rejects_missing_unsupported_or_invalid_addresses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    contents: str,
    message: str,
) -> None:
    mock_hvc(monkeypatch, {})
    config = tmp_path / "household.local.toml"
    config.write_text(contents, encoding="utf-8")
    assert waste_calendar.main([str(config)], reference_date=REFERENCE) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert message in captured.err
    assert "private input" not in captured.err


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        ([], hvc.AddressNotFound),
        ([MATCH | {"house_number_letter": "a"}], hvc.AddressNotFound),
        (
            {"success": False, "message": "No waste pickup for private input."},
            hvc.AddressNotFound,
        ),
        ([MATCH, MATCH | {"bagid": "0000000000000002"}], hvc.AmbiguousAddress),
        ([MATCH | {"bagid": 123}], hvc.MalformedResponse),
        ([MATCH | {"house_number_extension": None}], hvc.MalformedResponse),
        ({"message": "private input"}, hvc.MalformedResponse),
        (b"not JSON: private input", hvc.MalformedResponse),
    ],
)
def test_address_lookup_failures(
    monkeypatch: pytest.MonkeyPatch, payload: object, error: type[hvc.HvcError]
) -> None:
    mock_hvc(monkeypatch, {LOOKUP: payload})
    with pytest.raises(error) as failure:
        hvc.fetch_collections(HOME_ADDRESS, REFERENCE)
    assert "private input" not in str(failure.value)
    assert HVC_ID not in str(failure.value)


@pytest.mark.parametrize(
    ("route", "payload", "message"),
    [
        (
            LOOKUP,
            {"success": False, "message": "private input"},
            "no exact address match",
        ),
        (f"{CALENDAR}/2027", URLError("private input"), "unavailable"),
        (f"{CALENDAR}/2027", TimeoutError("private input"), "unavailable"),
        (
            f"{CALENDAR}/2027",
            HTTPError(
                f"https://www.hvcgroep.nl/?bagid={HVC_ID}",
                404,
                "private input",
                Message(),
                None,
            ),
            "unavailable",
        ),
        (
            f"{CALENDAR}/2027",
            {"success": False, "message": "private input"},
            "unavailable",
        ),
        (f"{CALENDAR}/2027", [collection("2027-02-29", 2)], "invalid response"),
        (f"{CALENDAR}/2027", [collection("20270101", 2)], "invalid response"),
        (f"{CALENDAR}/2027", [collection("2027-01-01", True)], "invalid response"),
        (f"{CALENDAR}/2027", b" " * (1024 * 1024 + 1), "invalid response"),
        pytest.param(
            f"{CALENDAR}/2027",
            lambda: MockResponse(b"[]", length=4),
            "invalid response",
            id="truncated-http-body",
        ),
        (STREAMS, [], "invalid response"),
        (STREAMS, b'{"#cache":NaN}', "invalid response"),
        (STREAMS, {"2": {"title": "private input\n"}}, "invalid response"),
    ],
)
def test_cli_does_not_display_incomplete_calendars_or_raw_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    route: str,
    payload: object,
    message: str,
) -> None:
    config = tmp_path / "household.local.toml"
    config.write_text(HOME + ADDRESS, encoding="utf-8")
    mock_hvc(
        monkeypatch,
        {
            LOOKUP: [MATCH],
            f"{CALENDAR}/2026": [collection("2026-12-31", 2)],
            f"{CALENDAR}/2027": [],
            STREAMS: {"2": {"title": "restafval"}},
            route: payload() if callable(payload) else payload,
        },
    )
    assert waste_calendar.main([str(config)], reference_date=REFERENCE) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert message in captured.err
    assert "private input" not in captured.err
    assert "1234ZX" not in captured.err
    assert HVC_ID not in captured.err


@pytest.mark.parametrize(("letter", "addition"), [("a", ""), ("", "biS")])
def test_single_suffix_maps_to_its_own_field(
    monkeypatch: pytest.MonkeyPatch, letter: str, addition: str
) -> None:
    match = MATCH | {"house_number_letter": letter, "house_number_extension": addition}
    address = DutchAddress("1234ZX", 27, letter or None, addition or None)
    mock_hvc(
        monkeypatch,
        {
            LOOKUP: [MATCH, match],
            f"{CALENDAR}/2026": [collection("2026-12-31", 8)],
            f"{CALENDAR}/2027": [],
            STREAMS: {"#cache": {"max-age": 3600}},
        },
    )
    assert hvc.fetch_collections(address, REFERENCE) == (
        WasteCollection(REFERENCE, "Unknown waste stream (8)", "hvc", "8"),
    )


def schedule_routes(next_year: object) -> dict[str, object]:
    return {
        LOOKUP: [MATCH],
        f"{CALENDAR}/2026": [collection("2026-12-29", 2), collection("2027-01-04", 2)],
        f"{CALENDAR}/2027": next_year,
        STREAMS: {"2": {"title": "GFT"}, "3": {"title": "Restafval"}},
    }


def test_schedule_reports_coverage_until_the_end_of_the_published_next_year(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    published = [collection("2027-01-04", 2), collection("2027-01-11", 3)]
    requests = mock_hvc(monkeypatch, schedule_routes(published))
    schedule = hvc.fetch_schedule(HOME_ADDRESS, date(2026, 12, 26))
    assert schedule.covered_until == date(2027, 12, 31)
    assert [
        (c.collection_date.isoformat(), c.waste_type) for c in schedule.collections
    ] == [
        ("2026-12-29", "GFT"),
        ("2027-01-04", "GFT"),
        ("2027-01-11", "Restafval"),
    ]
    assert len(requests) == 4  # lookup, two calendars and the stream names


@pytest.mark.parametrize(
    "unpublished",
    [
        [],  # an empty calendar
        [collection("2026-12-29", 2)],  # only the overlap into the old year
        hvc.ServiceUnavailable("calendar for 2027"),  # or the provider refusing
    ],
)
def test_schedule_does_not_call_an_unpublished_next_year_complete(
    monkeypatch: pytest.MonkeyPatch, unpublished: object
) -> None:
    routes = schedule_routes(unpublished)
    mock_hvc(monkeypatch, routes)
    schedule = hvc.fetch_schedule(HOME_ADDRESS, date(2026, 12, 26))
    assert schedule.covered_until == date(2026, 12, 31)
    assert [c.collection_date.isoformat() for c in schedule.collections] == [
        "2026-12-29"
    ]


def test_schedule_asks_for_the_next_year_only_from_november(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routes = schedule_routes([])
    del routes[f"{CALENDAR}/2027"]  # a request for 2027 would fail the test
    requests = mock_hvc(monkeypatch, routes)
    schedule = hvc.fetch_schedule(HOME_ADDRESS, date(2026, 6, 1))
    assert schedule.covered_until == date(2026, 12, 31)
    assert [route for _, route in requests].count(f"{CALENDAR}/2026") == 1


def test_schedule_fails_when_the_current_year_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    routes = schedule_routes([])
    routes[f"{CALENDAR}/2026"] = hvc.ServiceUnavailable("calendar for 2026")
    mock_hvc(monkeypatch, routes)
    with pytest.raises(hvc.ServiceUnavailable):
        hvc.fetch_schedule(HOME_ADDRESS, date(2026, 12, 26))
