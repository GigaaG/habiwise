"""The commute command is explicit, bounded and prints no private values."""

from pathlib import Path
from typing import Any

import pytest
from _here_support import (
    DESTINATION,
    KEY,
    NOW,
    ORIGIN,
    ROUTE,
    WAYPOINT,
    Opener,
    commute_file,
)
from _ndw_support import document, line, point, record

from habiwise import commute_cli, here_routing

ALONG = [ROUTE[8], ROUTE[9], ROUTE[10], ROUTE[11]]


@pytest.fixture(autouse=True)
def isolated_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HABIWISE_CREDENTIALS_FILE", "")
    monkeypatch.setenv(here_routing.API_KEY_ENV, KEY)


def run(args: list[str], *, opener: Any = None, ndw_opener: Any = None) -> int:
    return commute_cli.main(args, now=NOW, opener=opener, ndw_opener=ndw_opener)


def snapshot(tmp_path: Path) -> Path:
    path = tmp_path / "ndw.local.xml"
    path.write_bytes(
        document(
            record("Accident", point(*ROUTE[10], bearing=32)),  # on the route, same way
            record("Accident", point(*ROUTE[10], bearing=212)),  # other carriageway
            record("Accident", point(*ROUTE[10])),  # direction unknown
            record(
                "AbnormalTraffic",
                line(ALONG),
                extra="<sit:queueLength>900</sit:queueLength>",
            ),
            record(
                "Accident", point(*ROUTE[10], bearing=32), start="2026-12-18T06:00:00Z"
            ),
        )
    )
    return path


def test_without_live_nothing_is_requested_and_no_key_is_needed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(here_routing.API_KEY_ENV)
    opener = Opener()
    assert (
        run(
            ["--commute", str(commute_file(tmp_path, via=True)), "--later", "30"],
            opener=opener,
        )
        == 0
    )
    assert "Dry run" in capsys.readouterr().out and opener.urls == []


@pytest.mark.parametrize("later", [["30", "60", "90", "120"], ["0"], ["999"]])
def test_too_many_or_distant_departures_are_refused(
    later: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = [
        "--commute",
        str(commute_file(tmp_path, via=False)),
        "--live",
        "--later",
        *later,
    ]
    opener = Opener()
    assert run(args, opener=opener) == 2 and opener.urls == []
    assert "At most 4" in capsys.readouterr().err


def test_live_without_a_key_stops_before_any_request(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(here_routing.API_KEY_ENV)
    opener = Opener()
    assert (
        run(
            ["--commute", str(commute_file(tmp_path, via=False)), "--live"],
            opener=opener,
        )
        == 2
    )
    assert "HABIWISE_HERE_API_KEY" in capsys.readouterr().err and opener.urls == []


def test_a_live_run_reports_the_estimate_and_candidate_events_privately(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    opener = Opener()
    args = [
        "--commute",
        str(commute_file(tmp_path, via=True)),
        "--live",
        "--later",
        "30",
        "--ndw",
        str(snapshot(tmp_path)),
    ]
    assert run(args, opener=opener) == 0
    out = capsys.readouterr().out
    assert len(opener.urls) == 3 and "HERE requests sent: 3" in out
    assert (
        "Fastest route: 15 min" in out
        and "Preferred route (your waypoints): 15 min" in out
    )
    assert "Leaving in 30 min: 15 min" in out
    assert "2 reported situation(s) on the route in your direction" in out
    assert "1 more on the route with unknown direction" in out
    assert "direction unknown (may not apply):" in out
    assert "Advice: Leave now." in out
    assert (
        "1 on the opposite carriageway" in out and "1 not valid during the drive" in out
    )
    assert "queue 900 m" in out and "proof of the cause" in out
    assert "Compared (leave, drive, arrive):" in out and "08:00" in out
    for private in (KEY, ORIGIN, DESTINATION, WAYPOINT, "apiKey", "52.0"):
        assert private not in out


def test_the_ndw_feed_is_downloaded_once_when_asked(tmp_path: Path) -> None:
    downloads: list[object] = []

    class Download(Opener):
        def __call__(self, request: object, timeout: float) -> object:
            downloads.append(request)
            raise OSError

    args = [
        "--commute",
        str(commute_file(tmp_path, via=False)),
        "--live",
        "--fetch-ndw",
    ]
    assert run(args, opener=Opener(), ndw_opener=Download()) == 1
    assert len(downloads) == 1


def test_unavailable_traffic_events_are_reported_not_hidden(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = tmp_path / "broken.local.xml"
    broken.write_text("not xml", encoding="utf-8")
    args = [
        "--commute",
        str(commute_file(tmp_path, via=False)),
        "--live",
        "--ndw",
        str(broken),
    ]
    assert run(args, opener=Opener()) == 1
    assert "traffic events are unavailable" in capsys.readouterr().out


def test_a_failed_estimate_exits_nonzero_and_names_only_the_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["--commute", str(commute_file(tmp_path, via=False)), "--live"]
    assert run(args, opener=Opener(OSError("down"))) == 1
    out = capsys.readouterr().out
    assert "Fastest route: unavailable" in out and "HERE requests sent: 1" in out


def test_arrive_by_is_validated_before_any_request_and_shown_in_the_advice(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commute = str(commute_file(tmp_path, via=False))
    opener = Opener()
    assert (
        run(["--commute", commute, "--live", "--arrive-by", "nine"], opener=opener) == 2
    )
    assert opener.urls == [] and "--arrive-by" in capsys.readouterr().err
    on_time = ["--commute", commute, "--live", "--arrive-by", "08:20"]
    assert run(on_time, opener=opener) == 0
    out = capsys.readouterr().out
    assert "Advice: Expect significant delays." not in out
    assert "5 min before your latest arrival of 08:20" in out
    late_args = ["--commute", commute, "--live", "--arrive-by", "08:10"]
    assert run(late_args, opener=opener) == 0
    late = capsys.readouterr().out
    assert "Advice: Expect significant delays." in late
    assert "5 min after your latest arrival of 08:10" in late


def test_arrive_by_stays_on_today_so_a_missed_deadline_is_not_hidden() -> None:
    assert (
        commute_cli.parse_arrive_by("08:30", NOW)
        .isoformat()
        .startswith("2026-12-17T08:30")
    )
    past = commute_cli.parse_arrive_by("07:30", NOW)  # before NOW: already missed
    assert past.isoformat().startswith("2026-12-17T07:30") and past < NOW
