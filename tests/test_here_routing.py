"""HERE adapter: neutral routes, bounded requests, no retries, no leaked text."""

import copy
import io
import json
from email.message import Message
from typing import Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest
from _here_support import (
    KEY,
    NOW,
    ORIGIN,
    ROUTE,
    ROUTES,
    WAYPOINT,
    Opener,
    Response,
    commute_file,
)

from habiwise import here_routing
from habiwise.commute import Commute, load_commute


def commute(tmp_path_factory: pytest.TempPathFactory, *, via: bool) -> Commute:
    return load_commute(commute_file(tmp_path_factory.mktemp("c"), via=via))


@pytest.fixture
def plain(tmp_path_factory: pytest.TempPathFactory) -> Commute:
    return commute(tmp_path_factory, via=False)


@pytest.fixture
def pinned(tmp_path_factory: pytest.TempPathFactory) -> Commute:
    return commute(tmp_path_factory, via=True)


def queries(opener: Opener) -> list[dict[str, list[str]]]:
    return [parse_qs(urlsplit(url).query) for url in opener.urls]


def test_a_route_becomes_neutral_and_unavailable_fields_stay_none() -> None:
    parsed = here_routing.parse_routes(ROUTES, ("fastest", "alternative"), NOW)
    assert parsed is not None
    route = parsed[0]
    assert (route.seconds, route.typical_seconds, route.free_flow_seconds) == (
        900,
        800,
        700,
    )
    assert (route.delay_seconds, route.versus_typical_seconds) == (200, 100)
    assert route.road_numbers == ("A99", "N99") and len(route.path) == len(ROUTE)
    partial = copy.deepcopy(ROUTES)
    del partial["routes"][0]["sections"][0]["summary"]["baseDuration"]
    partial["routes"][0]["sections"][0]["summary"].pop("typicalDuration")
    again = here_routing.parse_routes(partial, ("fastest",), NOW)
    assert again is not None
    assert (again[0].free_flow_seconds, again[0].typical_seconds) == (None, None)
    assert again[0].delay_seconds is None


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {},
        {"routes": []},
        {"routes": ["x"]},
        {"routes": [{"sections": []}]},
        {"routes": [{"sections": [{"summary": {"length": 5}}]}]},
    ],
)
def test_unusable_responses_are_rejected(body: Any) -> None:
    assert here_routing.parse_routes(body, ("fastest",), NOW) is None


def test_a_broken_polyline_leaves_the_route_without_geometry() -> None:
    broken = copy.deepcopy(ROUTES)
    broken["routes"][0]["sections"][0]["polyline"] = "!!"
    parsed = here_routing.parse_routes(broken, ("fastest",), NOW)
    assert parsed is not None and parsed[0].path == ()


def test_the_estimate_without_waypoints_has_no_preferred_route(plain: Commute) -> None:
    opener = Opener()
    result = here_routing.estimate(
        plain, KEY, later_minutes=[60, 30], now=NOW, opener=opener
    )
    first, later30, later60 = queries(opener)
    assert (result.requests_sent, result.problems) == (3, ())
    assert first["alternatives"] == ["2"] and "polyline" in first["return"][0]
    assert "via" not in first and result.preferred is None
    assert later30["departureTime"] == ["2026-12-17T08:30:00+01:00"]
    assert later60["departureTime"] == ["2026-12-17T09:00:00+01:00"]
    assert (
        "polyline" not in later30["return"][0]
        and "typicalDuration" in later30["return"][0]
    )
    assert [item.minutes_ahead for item in result.later] == [30, 60]
    assert result.fastest is not None and result.pinned is result.fastest


def test_waypoints_give_a_separate_preferred_route_that_later_departures_follow(
    pinned: Commute,
) -> None:
    opener = Opener()
    result = here_routing.estimate(
        pinned, KEY, later_minutes=[30], now=NOW, opener=opener
    )
    fastest, preferred, later = queries(opener)
    assert "via" not in fastest
    assert preferred["via"] == [f"{WAYPOINT}!passThrough=true"]
    assert later["via"] == preferred["via"]
    assert result.preferred is not None and result.preferred.kind == "preferred"
    assert result.fastest is not None and result.fastest.kind == "fastest"
    assert result.pinned is result.preferred
    assert (
        result.later[0].route is not None and result.later[0].route.kind == "preferred"
    )


@pytest.mark.parametrize("minutes", [[0], [-5], [241], [30, 60, 90, 120]])
def test_an_estimate_beyond_the_budget_is_refused_before_any_request(
    minutes: list[int], plain: Commute
) -> None:
    opener = Opener()
    with pytest.raises(ValueError):
        here_routing.estimate(plain, KEY, later_minutes=minutes, opener=opener)
    assert opener.urls == []


def test_waypoints_use_up_one_request_of_the_budget(pinned: Commute) -> None:
    with pytest.raises(ValueError, match="more than"):
        here_routing.estimate(pinned, KEY, later_minutes=[30, 60, 90], opener=Opener())


def rejection(code: int) -> HTTPError:
    body = io.BytesIO(json.dumps({"title": f"secret {KEY} {ORIGIN}"}).encode())
    return HTTPError("https://router.invalid/", code, "Failed", Message(), body)


@pytest.mark.parametrize(
    "reply",
    [rejection(401), rejection(429), rejection(500), OSError("down"), {"routes": []}],
)
def test_the_first_failure_stops_the_estimate_without_retrying(
    reply: Any, pinned: Commute
) -> None:
    opener = Opener(reply)
    result = here_routing.estimate(
        pinned, KEY, later_minutes=[30, 60], now=NOW, opener=opener
    )
    assert len(opener.urls) == result.requests_sent == 1
    assert result.fastest is None and result.preferred is None
    assert [item.route for item in result.later] == [None, None]
    shown = repr(result)
    assert KEY not in shown and ORIGIN not in shown and "secret" not in shown
    assert len(result.problems) == 1


def test_a_failure_part_way_keeps_what_was_already_estimated(pinned: Commute) -> None:
    answers: list[Any] = [ROUTES, rejection(429)]

    def opener(request: Any, timeout: float) -> Any:
        reply = answers.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return Response(reply)

    result = here_routing.estimate(
        pinned, KEY, later_minutes=[30], now=NOW, opener=opener
    )
    assert result.fastest is not None and result.preferred is None
    assert result.requests_sent == 2 and result.problems == ("preferred: HTTP 429",)


class Compressed(Response):
    def __init__(self, raw: bytes) -> None:
        super().__init__({})
        self.seek(0)
        self.truncate()
        self.write(raw)
        self.seek(0)
        self.headers["Content-Encoding"] = "gzip"


@pytest.mark.parametrize("raw", [b"not gzip at all", b"\x1f\x8b\x08\x00broken"])
def test_an_unreadable_compressed_body_is_a_failed_reply_not_a_crash(
    raw: bytes,
) -> None:
    def opener(request: Any, timeout: float) -> Any:
        return Compressed(raw)

    step = here_routing.Step("x", here_routing.ROUTER, ())
    reply = here_routing.send(step, KEY, here_routing.Budget(), opener)
    assert reply.body is None and reply.status == 200


def test_the_budget_refuses_an_extra_request() -> None:
    budget = here_routing.Budget(1)
    budget.take()
    with pytest.raises(RuntimeError):
        budget.take()


def test_the_key_comes_from_the_credential_file(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(here_routing.API_KEY_ENV, "")  # restored at teardown
    file = tmp_path / "private.env"
    file.write_text(f"{here_routing.API_KEY_ENV}={KEY}\n", encoding="utf-8")
    assert here_routing.load_api_key(file) == KEY
    monkeypatch.setenv(here_routing.API_KEY_ENV, "")
    assert here_routing.load_api_key(tmp_path / "missing.env") == ""
