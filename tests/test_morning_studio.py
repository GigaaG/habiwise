import json
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType

import pytest

from habiwise.home import Coordinates
from habiwise.morning_studio import main
from habiwise.open_meteo import WeatherProviderError
from habiwise.weather import (
    Aggregation,
    CurrentConditions,
    HourlyForecast,
    WeatherForecast,
    WeatherValues,
    WeatherVariable,
)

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
    assert main([str(config), "--output-dir", str(tmp_path)], now=NOW) == 0
    output = tmp_path / "live.local.js"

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
    assert main([str(config), "--output-dir", str(tmp_path)], now=NOW) == 0
    output = tmp_path / "live.local.js"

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
    assert main([str(config), "--output-dir", str(tmp_path)], now=NOW) == 2
    assert not output.exists()
    assert "Configuration error" in capsys.readouterr().err


COORDINATES = "[home.coordinates]\nlatitude = 52.123456\nlongitude = 4.654321\n"


def _forecast(retrieved_at: datetime, *, rain: float = 0.0) -> WeatherForecast:
    def values(temperature: float) -> WeatherValues:
        return MappingProxyType(
            {
                WeatherVariable.TEMPERATURE: temperature,
                WeatherVariable.APPARENT_TEMPERATURE: temperature - 2,
                WeatherVariable.PRECIPITATION: rain,
                WeatherVariable.WIND_SPEED: 20.0,
            }
        )

    first = retrieved_at.replace(minute=0, second=0, microsecond=0)
    hourly = tuple(
        HourlyForecast(first + timedelta(hours=i), timedelta(hours=1), values(-1.0))
        for i in range(1, 49)
    )
    current = CurrentConditions(
        first,
        timedelta(minutes=15),
        values(0.5),
        Aggregation.INTERPOLATED_HOURLY_MAX,
    )
    grid = Coordinates(52.125, 4.655)
    return WeatherForecast(
        "Open-Meteo", "knmi_model", grid, grid, retrieved_at, current, hourly
    )


class _Provider:
    def __init__(self, *replies: WeatherForecast | Exception) -> None:
        self.replies = list(replies)
        self.calls: list[Coordinates] = []

    def __call__(self, coordinates: Coordinates) -> WeatherForecast:
        self.calls.append(coordinates)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _run(
    tmp_path: Path, *flags: str, now: datetime = NOW, provider: _Provider | None = None
) -> int:
    config = tmp_path / "household.local.toml"
    if not config.exists():
        config = _config(tmp_path, COORDINATES)
    return main(
        [str(config), "--output-dir", str(tmp_path / "data"), *flags],
        now=now,
        fetch=provider or _Provider(),
    )


def _weather(tmp_path: Path) -> dict[str, object]:
    stored = json.loads((tmp_path / "data" / "live.local.json").read_text("utf-8"))
    assert _snapshot(tmp_path / "data" / "live.local.js") == stored
    weather: dict[str, object] = stored["weather"]
    return weather


def test_offline_snapshot_reports_weather_as_not_refreshed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _offline(monkeypatch)
    provider = _Provider()
    assert _run(tmp_path, provider=provider) == 0
    assert provider.calls == []
    assert _weather(tmp_path) == {
        "provenance": "unavailable",
        "reason": "not-refreshed",
    }


def test_refresh_stores_one_forecast_and_offline_runs_reuse_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _offline(monkeypatch)
    provider = _Provider(_forecast(NOW, rain=0.6))
    assert _run(tmp_path, "--refresh", provider=provider) == 0

    assert provider.calls == [Coordinates(52.123456, 4.654321)]
    weather = _weather(tmp_path)
    assert weather["provenance"] == "real"
    assert weather["retrievedAt"] == "2026-12-15T07:30:00+01:00"
    assert weather["lastRefresh"] == {
        "attemptedAt": "2026-12-15T07:30:00+01:00",
        "result": "stored",
    }
    hourly = weather["hourly"]
    assert isinstance(hourly, list) and len(hourly) == 48
    assert {item["kind"] for item in weather["advice"]} == {  # type: ignore[attr-defined]
        "clothing",
        "umbrella",
        "frost",
    }
    text = (tmp_path / "data" / "live.local.json").read_text("utf-8")
    assert "52.12" not in text and "4.65" not in text

    # A second refresh within 15 minutes makes no request.
    later = NOW + timedelta(minutes=10)
    assert _run(tmp_path, "--refresh", now=later, provider=provider) == 0
    assert len(provider.calls) == 1

    # Hours later, without a request, the same forecast is stale and gives no advice.
    stale = NOW + timedelta(hours=3)
    assert _run(tmp_path, now=stale, provider=provider) == 0
    weather = _weather(tmp_path)
    assert weather["provenance"] == "stale"
    assert weather["advice"] == []
    assert len(weather["hourly"]) == 45  # type: ignore[arg-type]
    assert weather["lastRefresh"]["result"] == "stored"  # type: ignore[index]

    # Once every forecast hour has passed, the weather is unavailable.
    assert _run(tmp_path, now=NOW + timedelta(days=3), provider=provider) == 0
    assert _weather(tmp_path)["reason"] == "expired"


def test_provider_failure_keeps_the_previous_forecast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _offline(monkeypatch)
    provider = _Provider(
        _forecast(NOW), WeatherProviderError("Open-Meteo is unavailable.")
    )
    assert _run(tmp_path, "--refresh", provider=provider) == 0
    later = NOW + timedelta(minutes=20)
    assert _run(tmp_path, "--refresh", now=later, provider=provider) == 1

    assert len(provider.calls) == 2
    weather = _weather(tmp_path)
    assert weather["provenance"] == "real"
    assert weather["retrievedAt"] == "2026-12-15T07:30:00+01:00"
    assert weather["lastRefresh"] == {
        "attemptedAt": "2026-12-15T07:50:00+01:00",
        "result": "provider-error",
    }
    assert "previous forecast was kept" in capsys.readouterr().err

    # The failed attempt also counts towards the minimum interval.
    assert (
        _run(tmp_path, "--refresh", now=later + timedelta(minutes=5), provider=provider)
        == 0
    )
    assert len(provider.calls) == 2


def test_simulated_weather_is_labelled_and_needs_no_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _offline(monkeypatch)
    provider = _Provider()
    assert _run(tmp_path, "--simulate", provider=provider) == 0
    assert provider.calls == []
    weather = _weather(tmp_path)
    assert weather["provenance"] == "simulated"
    assert weather["advice"]
    # Simulated weather stays simulated in later offline runs, also when old.
    assert _run(tmp_path, now=NOW + timedelta(hours=6)) == 0
    assert _weather(tmp_path)["provenance"] == "simulated"


def test_refresh_requires_coordinates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _offline(monkeypatch)
    _config(tmp_path, '[home.address]\npostal_code = "1234 ZZ"\nhouse_number = 9\n')
    provider = _Provider()
    assert _run(tmp_path, "--refresh", provider=provider) == 2
    assert provider.calls == []
    assert not (tmp_path / "data").exists()


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        '{"schema": "habiwise.morning-studio.live", "version": "9.0.0", "weather": {}}',
        '{"schema": "habiwise.morning-studio.live", "version": "0.1.0", '
        '"weather": {"provenance": "real", "hourly": "broken"}}',
    ],
)
def test_incompatible_stored_snapshot_is_left_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str
) -> None:
    _offline(monkeypatch)
    stored = tmp_path / "data" / "live.local.json"
    stored.parent.mkdir()
    stored.write_text(content, encoding="utf-8")
    provider = _Provider(_forecast(NOW))
    assert _run(tmp_path, "--refresh", provider=provider) == 2
    assert provider.calls == []
    assert stored.read_text(encoding="utf-8") == content
