"""Translate the observed HVC website responses into local collection dates."""

import json
from datetime import date
from http.client import HTTPException, HTTPMessage
from typing import IO, NoReturn
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from habiwise.home import DutchAddress, InvalidAddress
from habiwise.waste import WasteCollection, WasteSchedule

_BASE_URL = "https://www.hvcgroep.nl"
_LOOKUP = "/proxy/api/app/v1/addresses/find"
_STREAMS = "/api/waste-streams"
_CALENDAR = "/proxy/api/app/v2/waste/pickup/calendar"
_TIMEOUT = 5
_MAX_BYTES = 1024 * 1024


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(
        self,
        req: Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> None:
        # Keep household-related requests on the captured HVC endpoints.
        return None


_OPENER = build_opener(_NoRedirects())


class HvcError(ValueError):
    """HVC could not supply a complete calendar."""


class ServiceUnavailable(HvcError):
    def __init__(self, stage: str) -> None:
        super().__init__(f"HVC {stage} is unavailable.")


class MalformedResponse(HvcError):
    def __init__(self, stage: str) -> None:
        super().__init__(f"HVC {stage} returned an invalid response.")


class AddressNotFound(HvcError):
    def __init__(self) -> None:
        super().__init__("HVC found no exact address match with a pickup calendar.")


class AmbiguousAddress(HvcError):
    def __init__(self) -> None:
        super().__init__("HVC returned multiple exact address matches.")


def fetch_collections(
    address: DutchAddress, reference_date: date
) -> tuple[WasteCollection, ...]:
    """Fetch complete, upcoming HVC dates from both requested calendar years."""
    bag_id = _lookup_address(address)
    upcoming = {
        (day, stream_id)
        for year in (reference_date.year, reference_date.year + 1)
        for day, stream_id in _calendar(bag_id, year)
        if day >= reference_date
    }
    if not upcoming:
        return ()

    titles = _stream_titles()
    return tuple(
        WasteCollection(
            day,
            titles.get(stream_id, f"Unknown waste stream ({stream_id})"),
            "hvc",
            stream_id,
        )
        for day, stream_id in sorted(upcoming)
    )


NEXT_YEAR_FROM_MONTH = 11
"""The next year's calendar is only requested from this month on."""


def fetch_schedule(address: DutchAddress, reference_date: date) -> WasteSchedule:
    """Fetch the upcoming dates and say how far HVC's calendar is known to reach.

    The reference year must succeed. The next year is requested only from November
    on, and when it is unpublished or unavailable the schedule is reported as
    covered until the end of the reference year instead of failing or pretending
    to be complete.
    """
    bag_id = _lookup_address(address)
    year = reference_date.year
    entries = set(_calendar(bag_id, year))
    covered_until = date(year, 12, 31)
    if reference_date.month >= NEXT_YEAR_FROM_MONTH:
        try:
            following = set(_calendar(bag_id, year + 1))
        except ServiceUnavailable:
            following = set()
        if any(day.year == year + 1 for day, _ in following):
            entries |= following
            covered_until = date(year + 1, 12, 31)
    upcoming = sorted(
        (day, stream)
        for day, stream in entries
        if reference_date <= day <= covered_until
    )
    titles = _stream_titles() if upcoming else {}
    return WasteSchedule(
        tuple(
            WasteCollection(
                day,
                titles.get(stream, f"Unknown waste stream ({stream})"),
                "hvc",
                stream,
            )
            for day, stream in upcoming
        ),
        covered_until,
    )


def _lookup_address(address: DutchAddress) -> str:
    stage = "address lookup"
    payload = _request_json(
        _LOOKUP,
        stage,
        {"postal_code": address.postal_code, "house_number": str(address.house_number)},
    )
    if isinstance(payload, dict) and payload.get("success") is False:
        raise AddressNotFound()
    if not isinstance(payload, list):
        raise MalformedResponse(stage)

    matches: list[str] = []
    for row in payload:
        if not isinstance(row, dict):
            raise MalformedResponse(stage)
        letter = row.get("house_number_letter")
        addition = row.get("house_number_extension")
        bag_id = row.get("bagid")
        if (
            not isinstance(letter, str)
            or not isinstance(addition, str)
            or not isinstance(bag_id, str)
            or not bag_id.strip()
            or not bag_id.isprintable()
        ):
            raise MalformedResponse(stage)
        try:
            candidate = DutchAddress.parse(
                row.get("postal_code"),
                row.get("house_number"),
                letter or None,
                addition or None,
            )
        except InvalidAddress:
            raise MalformedResponse(stage) from None
        if candidate == address:
            matches.append(bag_id)

    if not matches:
        raise AddressNotFound()
    if len(matches) != 1:
        raise AmbiguousAddress()
    return matches[0]


def _calendar(bag_id: str, year: int) -> list[tuple[date, str]]:
    stage = f"calendar for {year}"
    query = urlencode({"bagid": bag_id, "year": year})
    payload = _request_json(f"{_CALENDAR}?{query}", stage)
    if isinstance(payload, dict) and payload.get("success") is False:
        raise ServiceUnavailable(stage)
    if not isinstance(payload, list):
        raise MalformedResponse(stage)

    entries: list[tuple[date, str]] = []
    for row in payload:
        if not isinstance(row, dict):
            raise MalformedResponse(stage)
        day = row.get("ophaaldatum")
        stream_id = row.get("afvalstroom_id")
        if not isinstance(day, str) or type(stream_id) is not int or stream_id < 0:
            raise MalformedResponse(stage)
        try:
            parsed = date.fromisoformat(day)
        except ValueError:
            raise MalformedResponse(stage) from None
        if parsed.isoformat() != day:
            raise MalformedResponse(stage)
        entries.append((parsed, str(stream_id)))
    return entries


def _stream_titles() -> dict[str, str]:
    stage = "waste streams lookup"
    payload = _request_json(_STREAMS, stage)
    if isinstance(payload, dict) and payload.get("success") is False:
        raise ServiceUnavailable(stage)
    if not isinstance(payload, dict):
        raise MalformedResponse(stage)

    titles: dict[str, str] = {}
    for stream_id, row in payload.items():
        if stream_id.startswith("#"):
            continue
        if not (stream_id.isascii() and stream_id.isdecimal()) or not isinstance(
            row, dict
        ):
            raise MalformedResponse(stage)
        title = row.get("title")
        if not isinstance(title, str) or not title.strip() or not title.isprintable():
            raise MalformedResponse(stage)
        titles[stream_id] = title
    return titles


def _request_json(path: str, stage: str, data: dict[str, str] | None = None) -> object:
    request = Request(f"{_BASE_URL}{path}", headers={"Accept": "application/json"})
    if data is not None:
        request.data = json.dumps(data).encode("utf-8")
        request.add_header("Content-Type", "application/json")
    try:
        with _OPENER.open(request, timeout=_TIMEOUT) as response:
            if response.status != 200:
                raise ServiceUnavailable(stage)
            body = response.read(_MAX_BYTES + 1)
            content_length = response.headers.get("Content-Length")
    except HTTPError as error:
        error.close()
        raise ServiceUnavailable(stage) from None
    except (OSError, HTTPException):
        raise ServiceUnavailable(stage) from None
    if len(body) > _MAX_BYTES:
        raise MalformedResponse(stage)
    try:
        if content_length is not None and int(content_length) != len(body):
            raise ValueError("Incomplete HTTP body")
        payload: object = json.loads(body, parse_constant=_reject_nonfinite)
    except (ValueError, RecursionError):
        raise MalformedResponse(stage) from None
    return payload


def _reject_nonfinite(_: str) -> NoReturn:
    raise ValueError("Non-finite JSON number")
