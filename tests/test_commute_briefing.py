"""The commute block of the studio snapshot: neutral, bounded and private."""

import copy
import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from _here_support import KEY, ROUTE, ROUTES, Opener, commute_file
from _mvt_support import TileOpener
from _ndw_support import document, point, record

from habiwise import commute_briefing, here_routing
from habiwise.commute import load_commute
from habiwise.morning_studio import main

NOW = datetime(2026, 12, 17, 7, 0, tzinfo=UTC)  # 08:00 in Amsterdam
CONFIG = (
    '[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n'
    "[home.coordinates]\nlatitude = 52.123456\nlongitude = 4.654321\n"
)


def slow_routes() -> dict[str, Any]:
    slow = copy.deepcopy(ROUTES)
    slow["routes"][0]["sections"][0]["summary"]["duration"] = 2000
    return slow


class Feed:
    def __init__(self, data: bytes | Exception) -> None:
        self.data = data
        self.calls = 0

    def __call__(self, request: Any, timeout: float) -> Any:
        self.calls += 1
        if isinstance(self.data, Exception):
            raise self.data
        response = io.BytesIO(self.data)
        response.status = 200  # type: ignore[attr-defined]
        response.__enter__ = lambda: response  # type: ignore[method-assign]
        return response


def events() -> bytes:
    return document(
        record("Accident", point(*ROUTE[10], bearing=32), situation="a"),
        record("Accident", point(*ROUTE[12]), situation="b"),  # direction unknown
        record("Accident", point(*ROUTE[10], bearing=212), situation="c"),
    )


@pytest.fixture(autouse=True)
def credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HABIWISE_CREDENTIALS_FILE", "")
    monkeypatch.setenv(here_routing.API_KEY_ENV, KEY)


def refresh(tmp_path: Path, replies: Any = None, feed: Feed | None = None) -> Any:
    commute = load_commute(commute_file(tmp_path, via=False))
    return commute_briefing.refresh(
        commute,
        KEY,
        later_minutes=[30],
        arrive_by="08:30",
        now=NOW,
        opener=Opener(replies or slow_routes()),
        ndw_opener=feed or Feed(events()),
    )


def test_the_block_has_no_coordinates_and_separates_reported_from_possible(
    tmp_path: Path,
) -> None:
    block = refresh(tmp_path).block
    text = json.dumps(block)
    for private in ("52.0", "5.0", KEY, "SECRET", "Fictional"):
        assert private not in text
    assert block["journey"]["minutes"] == 33
    assert block["journey"]["arrival"].startswith("2026-12-17T08:33")
    advice = block["advice"]
    assert advice["action"] == "expect_delays"
    assert advice["cause"]["status"] == "possible"
    assert advice["cause"]["possible"] == [["accident", 1]]  # situation a only
    assert advice["cause"]["unconfirmed"] == 1  # b has no direction: not a cause
    assert block["events"]["oppositeDirection"] == 1
    assert block["later"][0]["minutesAhead"] == 30


def test_every_arrival_belongs_to_its_own_departure(tmp_path: Path) -> None:
    """The stored arrivals are for leaving at the retrieval time, not for leaving later.

    A client that shows "leave now" a few minutes after the retrieval must add the
    journey to its own clock (the studio does); it must never show the stored arrival
    as the arrival of a later departure.
    """
    block = refresh(tmp_path).block
    journey = block["journey"]
    departure = datetime.fromisoformat(journey["departure"])
    assert departure.astimezone(UTC) == datetime.fromisoformat(
        block["retrievedAt"]
    ).astimezone(UTC)
    # `minutes` is the duration rounded to whole minutes.
    drive = datetime.fromisoformat(journey["arrival"]) - departure
    assert abs(drive - timedelta(minutes=journey["minutes"])) < timedelta(seconds=30)
    for option in block["later"]:
        if option["available"]:
            gap = datetime.fromisoformat(option["arrival"]) - datetime.fromisoformat(
                option["departure"]
            )
            assert abs(gap - timedelta(minutes=option["minutes"])) < timedelta(
                seconds=30
            )


def test_the_drawing_is_local_metres_with_the_true_shape(tmp_path: Path) -> None:
    drawing = refresh(tmp_path).block["map"]
    path = drawing["routes"][0]["path"]
    xs = [x for x, _ in path]
    ys = [y for _, y in path]
    # 19 steps of 0.001 degrees: about 2.1 km north and 1.3 km east, centred.
    assert 1250 < max(xs) - min(xs) < 1350 and 2000 < max(ys) - min(ys) < 2200
    assert abs(min(xs) + max(xs)) <= 2 and abs(min(ys) + max(ys)) <= 2
    assert len(drawing["situations"]) == 1  # only the confirmed situation


def test_unavailable_events_are_not_replaced_by_guesses(tmp_path: Path) -> None:
    result = refresh(tmp_path, feed=Feed(OSError("down")))
    assert result.problems == ("the traffic events are unavailable",)
    block = result.block
    assert block["events"] == {"state": "unavailable"}
    assert block["advice"]["cause"]["status"] == "events_unavailable"
    assert block["map"]["situations"] == []


def test_a_missed_deadline_is_reported_not_moved_to_tomorrow(tmp_path: Path) -> None:
    commute = load_commute(commute_file(tmp_path, via=False))
    block = commute_briefing.refresh(
        commute,
        KEY,
        later_minutes=[],
        arrive_by="07:30",  # already past at 08:00
        now=NOW,
        opener=Opener(),
        ndw_opener=Feed(events()),
    ).block
    assert block is not None
    assert block["advice"]["latestArrival"].startswith("2026-12-17T07:30")
    assert block["advice"]["lateBySeconds"] > 0


@pytest.mark.parametrize(
    ("minutes", "state"), [(0, "real"), (15, "real"), (16, "stale"), (119, "stale")]
)
def test_a_block_ages_from_real_to_stale(
    minutes: int, state: str, tmp_path: Path
) -> None:
    block = refresh(tmp_path).block
    shown = commute_briefing.evaluate(
        block, NOW + timedelta(minutes=minutes), missing="x"
    )
    assert shown["provenance"] == state and shown["freshMinutes"] == 15


@pytest.mark.parametrize(("minutes", "reason"), [(121, "expired"), (-5, "clock")])
def test_an_old_or_future_block_is_dropped(
    minutes: int, reason: str, tmp_path: Path
) -> None:
    block = refresh(tmp_path).block
    shown = commute_briefing.evaluate(
        block, NOW + timedelta(minutes=minutes), missing="x"
    )
    assert shown == {"provenance": "unavailable", "reason": reason}


# -- the studio command ---------------------------------------------------------------


def studio(tmp_path: Path, *flags: str, now: datetime = NOW, **kwargs: Any) -> int:
    config = tmp_path / "household.local.toml"
    config.write_text(CONFIG, encoding="utf-8")
    base = [
        str(config),
        "--output-dir",
        str(tmp_path / "data"),
        "--zonneplan-cache",
        str(tmp_path / "none.json"),
    ]
    kwargs.setdefault("map_opener", TileOpener())
    return main([*base, *flags], now=now, **kwargs)


def commute_args(tmp_path: Path, via: bool = False) -> list[str]:
    return ["--commute", str(commute_file(tmp_path, via=via))]


def stored(tmp_path: Path) -> dict[str, Any]:
    text = (tmp_path / "data" / "live.local.json").read_text("utf-8")
    block: dict[str, Any] = json.loads(text)["commute"]
    return block


def test_without_the_flag_nothing_is_requested(tmp_path: Path) -> None:
    opener, feed = Opener(), Feed(events())
    assert studio(tmp_path, *commute_args(tmp_path), opener=opener) == 0
    assert opener.urls == [] and feed.calls == 0
    assert stored(tmp_path) == {"provenance": "unavailable", "reason": "not-refreshed"}


def test_refresh_stores_one_bounded_request_set_and_offline_runs_reuse_it(
    tmp_path: Path,
) -> None:
    opener, feed = Opener(slow_routes()), Feed(events())
    args = [*commute_args(tmp_path), "--refresh-commute", "--arrive-by", "09:00"]
    assert studio(tmp_path, *args, opener=opener, ndw_opener=feed) == 0
    assert len(opener.urls) == 3 and feed.calls == 1  # fastest + 30 + 60
    assert stored(tmp_path)["provenance"] == "real"
    later = studio(tmp_path, *commute_args(tmp_path), now=NOW + timedelta(minutes=30))
    assert later == 0 and len(opener.urls) == 3
    assert stored(tmp_path)["provenance"] == "stale"
    assert studio(tmp_path, now=NOW + timedelta(hours=3)) == 0
    assert stored(tmp_path)["reason"] == "expired"  # dropped, not extended


def test_the_cooldown_prevents_a_second_request_set(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    opener = Opener(slow_routes())
    args = [*commute_args(tmp_path), "--refresh-commute"]
    studio(tmp_path, *args, opener=opener, ndw_opener=Feed(events()))
    first = len(opener.urls)
    studio(
        tmp_path,
        *args,
        now=NOW + timedelta(minutes=5),
        opener=opener,
        ndw_opener=Feed(events()),
    )
    assert len(opener.urls) == first
    assert "less than 10 minutes ago" in capsys.readouterr().out
    studio(
        tmp_path,
        *args,
        now=NOW + timedelta(minutes=11),
        opener=opener,
        ndw_opener=Feed(events()),
    )
    assert len(opener.urls) == 2 * first


def test_a_failed_request_keeps_the_previous_estimate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = [*commute_args(tmp_path), "--refresh-commute"]
    studio(tmp_path, *args, opener=Opener(), ndw_opener=Feed(events()))
    status = studio(
        tmp_path,
        *args,
        now=NOW + timedelta(minutes=16),
        opener=Opener(OSError("down")),
        ndw_opener=Feed(events()),
    )
    assert status == 1
    assert stored(tmp_path)["provenance"] == "stale"  # the 16-minute-old one
    assert stored(tmp_path)["lastRefresh"]["result"] == "provider-error"
    err = capsys.readouterr().err
    assert KEY not in err and "52." not in err


def test_refresh_needs_the_commute_file_and_a_key(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = Opener()
    assert studio(tmp_path, "--refresh-commute", opener=opener) == 2
    monkeypatch.delenv(here_routing.API_KEY_ENV)
    args = [*commute_args(tmp_path), "--refresh-commute"]
    assert studio(tmp_path, *args, opener=opener) == 2
    assert opener.urls == []
    assert "HABIWISE_HERE_API_KEY" in capsys.readouterr().err


def test_too_many_departures_are_refused_before_any_request(tmp_path: Path) -> None:
    opener = Opener()
    args = [
        *commute_args(tmp_path, via=True),
        "--refresh-commute",
        "--later",
        "30",
        "60",
        "90",
    ]
    assert studio(tmp_path, *args, opener=opener) == 2 and opener.urls == []


def test_simulation_never_stores_a_commute(tmp_path: Path) -> None:
    assert studio(tmp_path, "--simulate", *commute_args(tmp_path)) == 0
    assert stored(tmp_path)["provenance"] == "unavailable"


def test_a_damaged_stored_commute_is_left_intact(tmp_path: Path) -> None:
    studio(tmp_path)
    path = tmp_path / "data" / "live.local.json"
    document_ = json.loads(path.read_text("utf-8"))
    document_["commute"] = {"provenance": "real", "retrievedAt": "nonsense"}
    path.write_text(json.dumps(document_), encoding="utf-8")
    before = path.read_text("utf-8")
    assert studio(tmp_path) == 2 and path.read_text("utf-8") == before


def test_the_route_map_gets_the_shared_base_map_from_cached_tiles(
    tmp_path: Path,
) -> None:
    tiles = TileOpener()
    args = [*commute_args(tmp_path), "--refresh-commute"]
    opener = Opener(slow_routes())
    assert (
        studio(
            tmp_path, *args, opener=opener, ndw_opener=Feed(events()), map_opener=tiles
        )
        == 0
    )
    drawing = stored(tmp_path)["map"]
    base = drawing["base"]
    assert base["attribution"].startswith("Kaartgegevens: Kadaster")
    # The base map is cut to what the 640 x 760 route panel can show, in the same
    # origin as the route, so every route point lies inside it with the panel padding.
    box = base["extentKm"]
    width, height = box["east"] - box["west"], box["north"] - box["south"]
    assert width / height == pytest.approx(640 / 760, rel=0.01)
    scale = 640 / width / 1000  # pixels per metre
    for route in drawing["routes"]:
        for east, north in route["path"]:
            px = 320 + (east / 1000 - (box["east"] + box["west"]) / 2) * scale * 1000
            py = 380 - (north / 1000 - (box["north"] + box["south"]) / 2) * scale * 1000
            assert 90 <= px <= 550 and 90 <= py <= 670
    assert 1 <= len(tiles.requests) <= 16
    fetched = len(tiles.requests)
    # Re-evaluating the stored estimate, as scene rotation does, requests nothing.
    studio(
        tmp_path,
        *commute_args(tmp_path),
        now=NOW + timedelta(minutes=5),
        map_opener=tiles,
    )
    assert len(tiles.requests) == fetched
    assert stored(tmp_path)["map"]["base"] == base


def test_a_failed_base_map_keeps_the_route_and_names_the_reason(tmp_path: Path) -> None:
    args = [*commute_args(tmp_path), "--refresh-commute"]
    opener = Opener(slow_routes())
    broken = TileOpener(fail=429)
    assert (
        studio(
            tmp_path, *args, opener=opener, ndw_opener=Feed(events()), map_opener=broken
        )
        == 0
    )
    block = stored(tmp_path)
    assert "base" not in block["map"] and block["map"]["routes"]
    assert block["mapProblem"] == "rate-limited" and len(broken.requests) == 1


def test_the_route_map_base_can_be_switched_off_in_the_commute_file(
    tmp_path: Path,
) -> None:
    path = commute_file(tmp_path, via=False)
    path.write_text(
        path.read_text(encoding="utf-8") + "\nbase_map = false\n", encoding="utf-8"
    )
    tiles = TileOpener()
    opener = Opener(slow_routes())
    args = ["--commute", str(path), "--refresh-commute"]
    assert (
        studio(
            tmp_path, *args, opener=opener, ndw_opener=Feed(events()), map_opener=tiles
        )
        == 0
    )
    assert "base" not in stored(tmp_path)["map"] and not tiles.requests
    path.write_text("origin = 'x'\nbase_map = 'yes'\n", encoding="utf-8")
    with pytest.raises(ValueError, match="base_map"):
        load_commute(path)
