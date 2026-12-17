"""The precipitation block in the Morning Studio snapshot: opt-in, bounded, honest."""

import json
import socket
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from _radar_support import (
    LATITUDE,
    LINK,
    LISTING,
    LONGITUDE,
    NAME,
    NOW,
    Opener,
    forecast_file,
)

from habiwise import precipitation_briefing as briefing
from habiwise.morning_studio import main

PREFIX = "window.HABIWISE_LIVE = "
HOME = (
    '[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n'
    f"[home.coordinates]\nlatitude = {LATITUDE}\nlongitude = {LONGITUDE}\n"
)
KEY_ENV = "HABIWISE_KNMI_OPEN_DATA_API_KEY"
AMSTERDAM = ZoneInfo("Europe/Amsterdam")


@pytest.fixture(autouse=True)
def key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV, "k" * 20)


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / "household.local.toml"
    path.write_text(HOME, encoding="utf-8")
    return path


def snapshot(directory: Path) -> dict[str, Any]:
    text = (directory / "live.local.js").read_text(encoding="utf-8")
    loaded: dict[str, Any] = json.loads(text[len(PREFIX) : -2])
    return loaded


def run(
    directory: Path,
    config: Path,
    *args: str,
    opener: Opener | None = None,
    minutes: int = 0,
) -> int:
    return main(
        [str(config), "--output-dir", str(directory), *args],
        now=NOW + timedelta(minutes=minutes),
        radar_opener=opener,
    )


def rain_later() -> bytes:
    values: Sequence[float | None] = [0.0] * 5 + [2.0, 4.0] + [0.0] * 18
    return forecast_file(values)


def test_without_the_option_nothing_is_requested(
    tmp_path: Path, config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("network"))
    assert run(tmp_path, config) == 0
    assert snapshot(tmp_path)["precipitation"] == {
        "provenance": "unavailable",
        "reason": "not-refreshed",
    }


def test_refresh_stores_series_advice_and_map_without_coordinates(
    tmp_path: Path, config: Path
) -> None:
    opener = Opener(rain_later())
    assert run(tmp_path, config, "--refresh-radar", opener=opener) == 0
    assert opener.urls == [LISTING, LINK, "https://storage.example.org/radar/file.h5"]
    block = snapshot(tmp_path)["precipitation"]
    assert block["provenance"] == "real"
    assert block["source"]["licence"] == "CC BY 4.0"
    assert [s["kind"] for s in block["series"]][:2] == ["observed", "forecast"]
    assert block["unit"] == "mm/h" and len(block["series"]) == 25
    advice = block["advice"]
    assert advice["code"] == "rain-expected"
    assert advice["startsAt"].startswith("2026-12-17T09:20")  # 08:20 UTC, local +01:00
    assert block["radar"]["size"] == 81 and len(block["radar"]["frames"]) == 25
    text = (tmp_path / "live.local.js").read_text(encoding="utf-8")
    for private in (str(LATITUDE), str(LONGITUDE), "52.12", "4.65"):
        assert private not in text


def test_the_cooldown_blocks_a_second_request_set_even_after_failure(
    tmp_path: Path, config: Path
) -> None:
    broken = Opener()
    broken.answers[LISTING] = 503
    assert run(tmp_path, config, "--refresh-radar", opener=broken) == 1
    assert (
        snapshot(tmp_path)["precipitation"]["lastRefresh"]["result"] == "server-error"
    )
    again = Opener(rain_later())
    assert run(tmp_path, config, "--refresh-radar", opener=again, minutes=4) == 0
    assert again.requests == []
    assert run(tmp_path, config, "--refresh-radar", opener=again, minutes=5) == 0
    assert len(again.requests) == 3


def test_an_unchanged_file_is_listed_but_not_downloaded_again(
    tmp_path: Path, config: Path
) -> None:
    opener = Opener(rain_later())
    run(tmp_path, config, "--refresh-radar", opener=opener)
    second = Opener(rain_later())
    assert run(tmp_path, config, "--refresh-radar", opener=second, minutes=6) == 0
    assert second.urls == [LISTING]
    assert snapshot(tmp_path)["precipitation"]["file"] == NAME


def test_a_failed_refresh_keeps_the_previous_nowcast_and_labels_it(
    tmp_path: Path, config: Path
) -> None:
    run(tmp_path, config, "--refresh-radar", opener=Opener(rain_later()))
    down = Opener()
    down.answers[LISTING] = TimeoutError()
    assert run(tmp_path, config, "--refresh-radar", opener=down, minutes=30) == 1
    block = snapshot(tmp_path)["precipitation"]
    assert block["provenance"] == "stale" and "advice" not in block
    assert block["lastRefresh"]["result"] == "timeout"


def test_the_nowcast_expires_when_its_last_step_has_passed(
    tmp_path: Path, config: Path
) -> None:
    run(tmp_path, config, "--refresh-radar", opener=Opener(rain_later()))
    assert run(tmp_path, config, minutes=121) == 0
    block = snapshot(tmp_path)["precipitation"]
    assert (block["provenance"], block["reason"]) == ("unavailable", "expired")


def test_a_missing_key_stops_with_a_clear_message(
    tmp_path: Path,
    config: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv(KEY_ENV)
    monkeypatch.setenv("HABIWISE_CREDENTIALS_FILE", "")
    assert run(tmp_path, config, "--refresh-radar", opener=Opener()) == 2
    message = capsys.readouterr().err
    assert KEY_ENV in message and "EDR" in message


def test_a_changed_household_never_shows_the_old_radar(
    tmp_path: Path, config: Path
) -> None:
    run(tmp_path, config, "--refresh-radar", opener=Opener(rain_later()))
    config.write_text(HOME.replace("52.12", "52.2"), encoding="utf-8")
    run(tmp_path, config)
    block = snapshot(tmp_path)["precipitation"]
    assert (block["provenance"], block["reason"]) == ("unavailable", "home-changed")


def test_a_changed_radius_downloads_again(tmp_path: Path, config: Path) -> None:
    run(tmp_path, config, "--refresh-radar", opener=Opener(rain_later()))
    radar = tmp_path / "radar.local.toml"
    radar.write_text("radius_km = 20\n", encoding="utf-8")
    again = Opener(rain_later())
    run(
        tmp_path,
        config,
        "--refresh-radar",
        "--radar",
        str(radar),
        opener=again,
        minutes=6,
    )
    assert len(again.requests) == 3
    assert snapshot(tmp_path)["precipitation"]["radar"]["size"] == 41


def test_refresh_needs_home_coordinates(tmp_path: Path) -> None:
    bare = tmp_path / "bare.local.toml"
    bare.write_text('[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n')
    assert run(tmp_path, bare, "--refresh-radar", opener=Opener()) == 2


def test_a_damaged_stored_block_is_never_overwritten(
    tmp_path: Path, config: Path
) -> None:
    run(tmp_path, config, "--refresh-radar", opener=Opener(rain_later()))
    document = snapshot(tmp_path)
    document["precipitation"]["radar"]["frames"].pop()
    (tmp_path / "live.local.json").write_text(json.dumps(document), encoding="utf-8")
    assert run(tmp_path, config) == 2


def test_freshness_labels_follow_the_age_of_the_radar_observation() -> None:
    from habiwise import knmi_radar

    region = knmi_radar.read_region(
        knmi_radar.RadarFile(NAME, rain_later()), (LATITUDE, LONGITUDE), 10
    )
    record = briefing.build_record(
        region, (LATITUDE, LONGITUDE), briefing.DEFAULT_CONFIG, NOW, NAME, AMSTERDAM
    )

    def label(minutes: int) -> str:
        block = briefing.evaluate(
            record, NOW + timedelta(minutes=minutes), AMSTERDAM, missing="x"
        )
        return str(block["provenance"])

    assert [label(m) for m in (0, 12, 13, 116)] == ["real", "real", "stale", "stale"]
    assert label(117) == "unavailable"
    assert (
        briefing.evaluate(record, NOW - timedelta(hours=1), AMSTERDAM, missing="x")[
            "reason"
        ]
        == "clock"
    )
    assert briefing.evaluate(None, NOW, AMSTERDAM, missing="not-refreshed") == {
        "provenance": "unavailable",
        "reason": "not-refreshed",
    }
    assert datetime.fromisoformat(record["retrievedAt"]).tzinfo is not UTC


@pytest.mark.parametrize(
    "body",
    [
        'provider = "other"\n',
        "radius_km = 5\n",
        "radius_km = true\n",
        'places = [{name = "A"}]\n',
        'places = [{name = "A", latitude = 99, longitude = 4}]\n',
        "not toml [",
    ],
)
def test_radar_configuration_is_validated(tmp_path: Path, body: str) -> None:
    path = tmp_path / "radar.local.toml"
    path.write_text(body, encoding="utf-8")
    with pytest.raises(ValueError):
        briefing.load_config(path)


def test_radar_configuration_reads_places(tmp_path: Path) -> None:
    path = tmp_path / "radar.local.toml"
    path.write_text(
        'radius_km = 30\n[[places]]\nname = "Alkmaar"\nlatitude = 52.63\nlongitude = 4.75\n',
        encoding="utf-8",
    )
    config = briefing.load_config(path)
    assert config.radius_km == 30 and config.places[0].name == "Alkmaar"
