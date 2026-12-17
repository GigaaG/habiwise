import json
import socket
from datetime import UTC, datetime
from pathlib import Path

import pytest

from habiwise.morning_studio import main

PREFIX = "window.HABIWISE_LIVE = "
NOW = datetime(2026, 12, 15, 6, 30, tzinfo=UTC)


def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        pytest.fail("The Morning Studio snapshot must not use the network")

    monkeypatch.setattr(socket, "socket", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def _snapshot(path: Path) -> dict[str, object]:
    text = path.read_text(encoding="utf-8")
    assert text.startswith(PREFIX) and text.endswith(";\n")
    loaded: dict[str, object] = json.loads(text[len(PREFIX) : -2])
    return loaded


def _config(tmp_path: Path, body: str) -> Path:
    config = tmp_path / "household.local.toml"
    header = '[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n'
    config.write_text(header + body, encoding="utf-8")
    return config


def test_writes_offline_solar_snapshot_without_location(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _offline(monkeypatch)
    config = _config(
        tmp_path, "[home.coordinates]\nlatitude = 52.123456\nlongitude = 4.654321\n"
    )
    output = tmp_path / "live.local.js"
    assert main([str(config), "--output", str(output)], now=NOW) == 0

    snapshot = _snapshot(output)
    assert snapshot["schema"] == "habiwise.morning-studio.live"
    assert snapshot["generatedAt"] == "2026-12-15T06:30:00+00:00"
    assert snapshot["timezone"] == "Europe/Amsterdam"
    solar = snapshot["solar"]
    assert isinstance(solar, dict)
    assert solar["provenance"] == "real"
    assert solar["date"] == "2026-12-15"
    assert solar["sunrise"].startswith("2026-12-15T08:")
    assert solar["sunrise"].endswith("+01:00")
    assert solar["sunset"].startswith("2026-12-15T16:")
    assert 7 * 3600 < solar["daylightSeconds"] < 8 * 3600
    assert solar["daylightChangeSeconds"] < 0
    text = output.read_text(encoding="utf-8")
    assert "52.12" not in text and "4.65" not in text


def test_reports_unavailable_solar_without_coordinates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _offline(monkeypatch)
    config = _config(
        tmp_path, '[home.address]\npostal_code = "1234 ZZ"\nhouse_number = 98765\n'
    )
    output = tmp_path / "live.local.js"
    assert main([str(config), "--output", str(output)], now=NOW) == 0

    snapshot = _snapshot(output)
    assert snapshot["solar"] == {
        "provenance": "unavailable",
        "reason": "missing-coordinates",
    }
    text = output.read_text(encoding="utf-8")
    assert "1234" not in text and "98765" not in text


def test_rejects_invalid_configuration_without_writing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "household.local.toml"
    config.write_text("[home]\ncountry_code = 5\n", encoding="utf-8")
    output = tmp_path / "live.local.js"
    assert main([str(config), "--output", str(output)], now=NOW) == 2
    assert not output.exists()
    assert "Configuration error" in capsys.readouterr().err
