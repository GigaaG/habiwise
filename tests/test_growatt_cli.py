"""Growatt command line: check, fetch and compare, with fictional answers."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from _growatt_support import (
    SERIAL,
    TOKEN,
    Opener,
    devices,
    energy,
    http_error,
    plants,
    power,
)
from _solar_support import JUNE, clear, forecast, household, store_weather

from habiwise import growatt
from habiwise._growatt_cli import main
from habiwise.solar_geometry import SolarGeometry
from habiwise.startup import load_home_profile

SOLAR = Path(__file__).parent.parent / "solar.example.toml"
NOW = datetime(2026, 6, 21, 10, 10, tzinfo=UTC)  # 12:10 local


@pytest.fixture(autouse=True)
def token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(growatt.TOKEN_ENV, TOKEN)


def _run(*args: str, opener: Opener | None = None) -> int:
    return main(list(args), clock=lambda: NOW, opener=opener, sleep=lambda _: None)


def _opener() -> Opener:
    return Opener(
        plant__list=plants(),
        device__list=devices(),
        plant__energy=energy(("2026-06-21", "3.3")),
        plant__power=lambda p: power(p["date"], {8: 1000.0, 9: 1000.0}),
    )


def test_check_shows_the_inverter_without_the_token_or_full_serial(
    capsys: pytest.CaptureFixture[str],
) -> None:
    opener = _opener()
    assert _run("check", opener=opener) == 0
    out = capsys.readouterr()
    assert opener.endpoints()[:2] == ["plant/list", "device/list"]
    assert "MIN/TLX" in out.out and f"…{SERIAL[-4:]}" in out.out
    assert TOKEN not in out.out + out.err and SERIAL not in out.out


def test_a_missing_token_is_explained_and_nothing_is_requested(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(growatt.TOKEN_ENV)
    opener = _opener()
    assert _run("check", opener=opener) == 2
    assert "HABIWISE_GROWATT_TOKEN" in capsys.readouterr().err
    assert not opener.requests


def test_a_rejected_token_is_reported_plainly(
    capsys: pytest.CaptureFixture[str],
) -> None:
    opener = _opener()
    opener.error = http_error(401)
    assert _run("check", opener=opener) == 2
    err = capsys.readouterr().err
    assert "rejected" in err and TOKEN not in err


def test_fetch_then_compare_uses_only_hours_with_both_sides(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = household(tmp_path)
    profile = load_home_profile(config)
    assert profile is not None and profile.coordinates is not None
    data = tmp_path / "data"
    store_weather(
        config,
        data,
        forecast(
            JUNE, SolarGeometry(profile.coordinates, profile.timezone), clear(0.9)
        ),
    )
    store = tmp_path / "g.sqlite"
    assert (
        _run(
            "fetch", str(config), "--store", str(store), "--days", "1", opener=_opener()
        )
        == 0
    )
    capsys.readouterr()
    status = _run(
        "compare",
        str(config),
        "--store",
        str(store),
        "--solar",
        str(SOLAR),
        "--output-dir",
        str(data),
        "--hourly",
    )
    out = capsys.readouterr().out
    assert status == 0
    assert "2 hour(s) compared · measured 2.00 kWh" in out
    assert "08:00 · measured 1000 Wh" in out and "09:00 · measured 1000 Wh" in out
    assert "not household consumption" in out
    assert "Growatt daily total for the whole day: 3.30 kWh" in out


def test_compare_without_stored_production_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = household(tmp_path)
    status = _run(
        "compare",
        str(config),
        "--store",
        str(tmp_path / "none.sqlite"),
        "--solar",
        str(SOLAR),
        "--output-dir",
        str(tmp_path),
    )
    assert status == 2
    assert "fetch" in capsys.readouterr().err


def test_check_probes_the_data_fetch_needs_and_names_the_next_step(
    capsys: pytest.CaptureFixture[str],
) -> None:
    opener = _opener()
    assert _run("check", opener=opener) == 0
    out = capsys.readouterr().out
    assert opener.endpoints() == [
        "plant/list",
        "device/list",
        "plant/energy",
        "plant/power",
    ]
    assert "Daily energy: works" in out and "fetch` can store" in out


def test_check_with_a_refused_plant_endpoint_stops_and_explains_for_classic(
    capsys: pytest.CaptureFixture[str],
) -> None:
    import json

    classic = devices().replace(b'"type": 7', b'"type": 1')
    opener = Opener(
        plant__list=plants(),
        device__list=classic,
        plant__energy=json.dumps({"error_code": 10012, "error_msg": "x"}).encode(),
        plant__power=power("2026-06-21", {8: 1.0}),
    )
    assert _run("check", opener=opener) == 1
    out = capsys.readouterr().out
    assert "classic" in out and "without a password" in out and "not advised" in out
    assert "plant/power" not in opener.endpoints()
    assert "Five-minute power: not tried" in out
