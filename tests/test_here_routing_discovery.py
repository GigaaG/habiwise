"""The HERE discovery script stays bounded, private and offline under test."""

import importlib.util
import io
import json
import sys
from datetime import datetime
from email.message import Message
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

import pytest

SCRIPTS = Path(__file__).parent.parent / "scripts"
KEY = "dummy-here-key-for-regression"
ORIGIN, DESTINATION, WAYPOINT = "52.01,5.01", "52.09,5.09", "52.05,5.04"
NOW = datetime(2026, 12, 17, 8, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))


def load() -> ModuleType:
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(
        "here_routing_discovery", SCRIPTS / "here_routing_discovery.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve annotations through it
    spec.loader.exec_module(module)
    return module


here = load()


def commute_file(tmp_path: Path, *, via: bool) -> Path:
    path = tmp_path / "commute.local.toml"
    lines = [f'origin = "{ORIGIN}"', f'destination = "{DESTINATION}"']
    if via:
        lines.append(f'via = ["{WAYPOINT}"]')
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


# A fictional route running north-east, with a southbound road next to it.
ROUTE = [(52.0 + i * 0.001, 5.0 + i * 0.001) for i in range(20)]
SECTION = {
    "summary": {
        "duration": 900,
        "baseDuration": 700,
        "typicalDuration": 800,
        "length": 20000,
    },
    "polyline": here.encode_polyline(ROUTE),
    "spans": [
        {
            "offset": 0,
            "length": 6000,
            "routeNumbers": [{"value": "A99", "direction": "north"}],
            "names": [{"value": "Fictional laan"}],
            "dynamicSpeedInfo": {"jamFactor": 5.0},
        },
        {
            "offset": 8,
            "length": 14000,
            "routeNumbers": [{"value": "N99"}],
            "dynamicSpeedInfo": {"jamFactor": 1.0},
        },
    ],
    "incidents": [
        {"type": "accident", "criticality": "major", "description": "SECRET"}
    ],
}
ROUTES = {
    "routes": [
        {"sections": [SECTION], "routeLabels": [{"name": {"value": "Fictional laan"}}]}
    ]
}


class Response(io.BytesIO):
    def __init__(self, body: object, status: int = 200) -> None:
        super().__init__(json.dumps(body).encode())
        self.status = status
        self.headers = Message()
        self.headers["Cache-Control"] = "max-age=0"
        self.headers["X-Unrelated"] = "ignored"

    def __enter__(self) -> "Response":
        return self


class Opener:
    def __init__(self, reply: Any = ROUTES) -> None:
        self.urls: list[str] = []
        self.reply = reply

    def __call__(self, request: Any, timeout: float) -> Any:
        self.urls.append(request.full_url)
        if isinstance(self.reply, Exception):
            raise self.reply
        return Response(self.reply)


def test_polyline_matches_documented_example_and_round_trips() -> None:
    points = here.decode_polyline("BFoz5xJ67i1B1B7PzIhaxL7Y")
    assert points[0] == pytest.approx((50.10228, 8.69821))
    assert len(points) == 4
    decoded = here.decode_polyline(here.encode_polyline(ROUTE))
    assert [pytest.approx(point) for point in ROUTE] == decoded


def test_plan_is_bounded_and_describes_without_private_values(tmp_path: Path) -> None:
    plain = here.plan_steps(here.load_commute(commute_file(tmp_path, via=False)), NOW)
    via = here.plan_steps(here.load_commute(commute_file(tmp_path, via=True)), NOW)
    assert len(plain) == len(via) == here.MAX_REQUESTS
    assert plain[-1].base == here.TRAFFIC and via[-1].base == here.ROUTER
    times = [dict(step.params)["departureTime"] for step in via[:3]]
    assert times == [
        "2026-12-17T08:00:00+01:00",
        "2026-12-17T08:30:00+01:00",
        "2026-12-17T09:00:00+01:00",
    ]
    assert f"{WAYPOINT}!passThrough=true" in dict(via[3].params)["via"]
    assert "typicalDuration" in dict(via[1].params)["return"]
    text = "\n".join(here.describe(step) for step in via)
    for private in (ORIGIN, DESTINATION, WAYPOINT):
        assert private not in text


def test_dry_run_sends_nothing_and_needs_no_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(here.API_KEY_ENV, raising=False)
    assert here.main(["--commute", str(commute_file(tmp_path, via=True))], now=NOW) == 0
    out = capsys.readouterr().out
    assert "Dry run" in out and ORIGIN not in out


def test_live_run_without_key_stops_before_any_request(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HABIWISE_CREDENTIALS_FILE", "")
    monkeypatch.delenv(here.API_KEY_ENV, raising=False)
    args = ["--commute", str(commute_file(tmp_path, via=False)), "--live"]
    assert here.main(args, now=NOW) == 2
    assert here.API_KEY_ENV in capsys.readouterr().err


def test_budget_refuses_a_fifth_request() -> None:
    budget = here.Budget()
    for _ in range(here.MAX_REQUESTS):
        budget.take()
    with pytest.raises(RuntimeError):
        budget.take()


def test_live_run_stays_private(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commute = here.load_commute(commute_file(tmp_path, via=True))
    opener = Opener()
    output = tmp_path / "detail.local.json"
    status = here.run(here.plan_steps(commute, NOW), KEY, output, None, opener)
    assert status == 0 and len(opener.urls) == 4
    assert all("apiKey=" in url for url in opener.urls)
    shown = capsys.readouterr().out + output.read_text(encoding="utf-8")
    for private in (KEY, ORIGIN, DESTINATION, WAYPOINT, "SECRET", "apiKey"):
        assert private not in shown
    assert "Fictional laan" in output.read_text(encoding="utf-8")  # names stay private
    assert "Fictional laan" not in capsys.readouterr().out
    assert "cache-control" in output.read_text(encoding="utf-8")
    assert "x-unrelated" not in output.read_text(encoding="utf-8")


@pytest.mark.parametrize("code", [401, 429, 500])
def test_a_failed_response_stops_the_run_and_hides_the_provider_title(
    code: int, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commute = here.load_commute(commute_file(tmp_path, via=False))
    title = f"Bad request near {ORIGIN} with {KEY}"
    body = io.BytesIO(json.dumps({"title": title}).encode())
    error = HTTPError("https://router.invalid/", code, "Failed", Message(), body)
    opener = Opener(error)
    output = tmp_path / "d.local.json"
    status = here.run(here.plan_steps(commute, NOW), KEY, output, None, opener)
    shown = capsys.readouterr().out + output.read_text(encoding="utf-8")
    assert status == 1 and len(opener.urls) == 1
    assert f"HTTP {code}" in shown
    for private in (KEY, ORIGIN, "Bad request"):
        assert private not in shown


@pytest.mark.parametrize(
    "reply",
    [
        {"routes": []},
        {"routes": [{"sections": [{"summary": {"length": 5}}]}]},
        {"notRoutes": 1},
    ],
)
def test_an_unusable_route_response_stops_the_run(
    reply: object, tmp_path: Path
) -> None:
    commute = here.load_commute(commute_file(tmp_path, via=True))
    opener = Opener(reply)
    status = here.run(
        here.plan_steps(commute, NOW), KEY, tmp_path / "d.local.json", None, opener
    )
    assert status == 1 and len(opener.urls) == 1


def test_missing_duration_fields_are_unavailable_not_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    partial = {
        "summary": {"duration": 600, "length": 9000},
        "polyline": SECTION["polyline"],
    }
    summary = here.summarise_route({"sections": [partial]})
    assert summary["seconds"] == {
        "duration": 600,
        "baseDuration": None,
        "typicalDuration": None,
        "length": 9000,
    }
    assert summary["trafficDelaySeconds"] is None
    assert summary["versusTypicalSeconds"] is None
    commute = here.load_commute(commute_file(tmp_path, via=False))
    reply = {"routes": [{"sections": [partial]}]}
    here.run(
        here.plan_steps(commute, NOW),
        KEY,
        tmp_path / "d.local.json",
        None,
        Opener(reply),
    )
    out = capsys.readouterr().out
    assert "free-flow unavailable" in out and "delay unavailable" in out
    assert "free-flow 0" not in out


def test_route_summary_reports_delay_roads_and_jams() -> None:
    summary = here.summarise_route(ROUTES["routes"][0])
    assert summary["trafficDelaySeconds"] == 200
    assert summary["versusTypicalSeconds"] == 100
    assert summary["roadNumbersMetres"] == {
        "A99": {"north": 6000},
        "N99": {"none": 14000},
    }
    assert summary["metresWithJamFactorAtLeast4"] == 6000
    assert summary["incidents"] == [{"type": "accident", "criticality": "major"}]


def ndw_snapshot(path: Path, events: list[tuple[float, float, int]]) -> Path:
    records = "".join(
        f'<sit:situationRecord xsi:type="sit:Accident"><sit:locationReference>'
        f"<loc:pointByCoordinates><loc:bearing>{bearing}</loc:bearing>"
        f"<loc:pointCoordinates><loc:latitude>{lat}</loc:latitude>"
        f"<loc:longitude>{lon}</loc:longitude></loc:pointCoordinates>"
        f"</loc:pointByCoordinates></sit:locationReference></sit:situationRecord>"
        for lat, lon, bearing in events
    )
    path.write_text(
        '<r xmlns:sit="http://datex2.eu/schema/3/situation" '
        'xmlns:loc="http://datex2.eu/schema/3/locationReferencing" '
        f'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">{records}</r>',
        encoding="utf-8",
    )
    return path


def test_ndw_events_are_separated_by_distance_and_direction(tmp_path: Path) -> None:
    on_route = ROUTE[10]
    snapshot = ndw_snapshot(
        tmp_path / "ndw.xml",
        [
            (on_route[0], on_route[1], 45),  # same carriageway, same direction
            (on_route[0], on_route[1], 225),  # opposite carriageway at the same spot
            (on_route[0], on_route[1] + 0.001, 45),  # a parallel road about 70 m away
            (on_route[0] + 0.1, on_route[1], 45),  # far away
        ],
    )
    result = here.correlate(ROUTE, here.ndw_geometries(snapshot))
    assert result == {
        "Accident": {
            "on-route-same-direction": 1,
            "on-route-opposite-direction": 1,
            "near-miss-within-150m": 1,
        }
    }
