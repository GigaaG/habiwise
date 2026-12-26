import json
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from _energy_support import SELECTION, TODAY, quarters, state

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
from habiwise.zonneplan_cache import StateFile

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


def test_snapshot_carries_the_day_context_in_the_household_timezone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _offline(monkeypatch)
    config = _config(tmp_path, "")
    routines = tmp_path / "routines.local.toml"
    routines.write_text('[routines]\ncommute_until = "07:00"\n', encoding="utf-8")
    argv = [str(config), "--output-dir", str(tmp_path)]
    assert main([*argv, "--routines", str(routines)], now=NOW) == 0

    context = _snapshot(tmp_path / "live.local.js")["context"]
    assert isinstance(context, dict)
    # 06:30 UTC is 07:30 in Amsterdam: Tuesday morning, but the window closed at 07:00.
    assert (context["date"], context["phase"]) == ("2026-12-15", "morning")
    assert context["commute"]["relevant"] is False
    assert context["commute"]["window"]["relevantUntil"] == "2026-12-15T07:00:00+01:00"
    assert context["origins"]["commute_until"] == "filled"


def test_default_routines_need_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _offline(monkeypatch)
    config = _config(tmp_path, "")
    assert main([str(config), "--output-dir", str(tmp_path)], now=NOW) == 0
    context: Any = _snapshot(tmp_path / "live.local.js")["context"]
    assert context["commute"]["relevant"] is True and context["origins"] == {}


def test_invalid_routines_are_rejected_without_writing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = _config(tmp_path, "")
    routines = tmp_path / "routines.local.toml"
    routines.write_text('[routines]\nworkdays = ["someday"]\n', encoding="utf-8")
    argv = [str(config), "--output-dir", str(tmp_path), "--routines", str(routines)]
    assert main(argv, now=NOW) == 2
    assert not (tmp_path / "live.local.js").exists()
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
    cache = ["--zonneplan-cache", str(tmp_path / "zonneplan.local.json")]
    return main(
        [str(config), "--output-dir", str(tmp_path / "data"), *cache, *flags],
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


def test_a_forecast_retrieved_after_the_attempt_is_real(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _offline(monkeypatch)
    times = iter([NOW, NOW + timedelta(seconds=3)])
    provider = _Provider(_forecast(NOW + timedelta(seconds=2), rain=0.6))
    config = _config(tmp_path, COORDINATES)
    output = tmp_path / "data"
    flags = [str(config), "--output-dir", str(output), "--refresh"]
    assert main(flags, clock=lambda: next(times), fetch=provider) == 0

    weather = _weather(tmp_path)
    assert weather["provenance"] == "real"
    assert weather["advice"]
    assert weather["lastRefresh"]["attemptedAt"] == "2026-12-15T07:30:00+01:00"  # type: ignore[index]


@pytest.mark.parametrize(
    "first", [_forecast(NOW), WeatherProviderError("Open-Meteo is unavailable.")]
)
def test_simulation_keeps_the_refresh_cooldown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    first: WeatherForecast | Exception,
) -> None:
    _offline(monkeypatch)
    provider = _Provider(first, _forecast(NOW))
    _run(tmp_path, "--refresh", provider=provider)
    later = NOW + timedelta(minutes=5)
    assert _run(tmp_path, "--simulate", now=later, provider=provider) == 0
    assert _weather(tmp_path)["provenance"] == "simulated"
    assert _run(tmp_path, "--refresh", now=later, provider=provider) == 0
    assert len(provider.calls) == 1


def test_another_home_never_shows_the_previous_forecast(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _offline(monkeypatch)
    assert _run(tmp_path, "--refresh", provider=_Provider(_forecast(NOW))) == 0
    assert _weather(tmp_path)["provenance"] == "real"

    _config(tmp_path, "[home.coordinates]\nlatitude = 51.5\nlongitude = 3.6\n")
    assert _run(tmp_path) == 0
    weather = _weather(tmp_path)
    assert weather["reason"] == "home-changed"
    assert weather["lastRefresh"]["result"] == "stored"  # type: ignore[index]

    _config(tmp_path, '[home.address]\npostal_code = "1234 ZZ"\nhouse_number = 9\n')
    assert _run(tmp_path) == 0
    assert _weather(tmp_path)["reason"] == "missing-coordinates"

    for path in (tmp_path / "data").iterdir():
        text = path.read_text(encoding="utf-8")
        assert "52.12" not in text and "51.5" not in text and "1234" not in text


def test_cached_zonneplan_prices_feed_the_household_block_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _offline(monkeypatch)
    cache = tmp_path / "zonneplan.local.json"
    StateFile(cache).save(state(*quarters(TODAY), fetched_at=NOW))
    before = cache.read_text(encoding="utf-8")
    now = NOW + timedelta(days=1)
    assert _run(tmp_path, now=now) == 0

    stored = json.loads((tmp_path / "data" / "live.local.json").read_text("utf-8"))
    household = stored["household"]
    assert household["provenance"] == "real"
    assert {item["id"] for item in household["advice"]} == {"dishwasher", "washer"}
    assert SELECTION.address_group not in json.dumps(stored)
    assert cache.read_text(encoding="utf-8") == before

    cache.write_text("{broken", encoding="utf-8")
    assert _run(tmp_path, now=now) == 0
    stored = json.loads((tmp_path / "data" / "live.local.json").read_text("utf-8"))
    assert stored["household"] == {
        "provenance": "unavailable",
        "reason": "cache-invalid",
    }
    assert cache.read_text(encoding="utf-8") == "{broken"
