from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from email.message import Message
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

import pytest

from habiwise import open_meteo, pdok, weather_forecast
from habiwise.home import Coordinates, DutchAddress, ResolvedAddress
from habiwise.home_cache import save_resolution
from habiwise.weather import Aggregation, WeatherVariable

HOME = '[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n'
MANUAL = "[home.coordinates]\nlatitude = 52.3\nlongitude = 5.1\n"
ADDRESS = '[home.address]\npostal_code = "1234 ZX"\nhouse_number = 27\n'
POINT = Coordinates(52.3, 5.1)
HOUR = datetime(2026, 10, 24, 23, tzinfo=UTC)
NOW = HOUR + timedelta(minutes=40)
MODEL = "knmi_harmonie_arome_netherlands"
BASELINE = {
    "temperature_2m": ("°C", 12.5),
    "relative_humidity_2m": ("%", 88),
    "apparent_temperature": ("°C", 11.0),
    "precipitation": ("mm", 0),
    "wind_speed_10m": ("km/h", 8.5),
    "wind_direction_10m": ("°", 312),
    "wind_gusts_10m": ("km/h", 17.5),
    "cloud_cover": ("%", 90),
    "weather_code": ("wmo code", 123),
}
EXTRAS = {
    "dew_point_2m": ("°C", 10.1),
    "pressure_msl": ("hPa", 1015.5),
    "surface_pressure": ("hPa", 1014.3),
    "cloud_cover_low": ("%", 12),
    "cloud_cover_mid": ("%", 24),
    "cloud_cover_high": ("%", 36),
    "shortwave_radiation": ("W/m²", 0),
    "direct_normal_irradiance": ("W/m²", 0),
    "diffuse_radiation": ("W/m²", 0),
}


@pytest.fixture
def document() -> dict[str, object]:
    epoch = int(HOUR.timestamp())
    variables = BASELINE | EXTRAS
    return {
        "latitude": 52.304,
        "longitude": 5.104,
        "utc_offset_seconds": 0,
        "generationtime_ms": 1.15,
        "current_units": {
            "time": "unixtime",
            "interval": "seconds",
            **{name: unit for name, (unit, _) in BASELINE.items()},
        },
        "current": {
            "time": epoch + 1800,
            "interval": 900,
            **{name: value for name, (_, value) in BASELINE.items()},
        },
        "hourly_units": {
            "time": "unixtime",
            **{name: unit for name, (unit, _) in variables.items()},
        },
        "hourly": {
            "time": [epoch + (i - 26) * 3600 for i in range(75)],
            **{name: [value] * 75 for name, (_, value) in variables.items()},
        },
    }


def mock_provider(
    monkeypatch: pytest.MonkeyPatch, reply: object, *, retrieved_at: datetime = NOW
) -> list[Request]:
    calls: list[Request] = []

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz: object = None) -> FixedDateTime:
            assert tz is UTC
            return cls.fromtimestamp(retrieved_at.timestamp(), tz=UTC)

    def open_url(request: Request, *, timeout: float) -> BytesIO:
        assert 0 < timeout <= 10
        calls.append(request)
        if isinstance(reply, Exception):
            raise reply
        return BytesIO(
            reply if isinstance(reply, bytes) else json.dumps(reply).encode()
        )

    def unexpected_geocoding(*args: object, **kwargs: object) -> None:
        pytest.fail("Weather must not contact PDOK")

    monkeypatch.setattr(pdok._OPENER, "open", unexpected_geocoding)
    monkeypatch.setattr(open_meteo, "datetime", FixedDateTime)
    monkeypatch.setattr(open_meteo._OPENER, "open", open_url)
    return calls


def section(document: dict[str, object], name: str) -> dict[str, object]:
    result = document[name]
    assert isinstance(result, dict)
    return result


def test_explicit_model_request_and_rolling_window(
    monkeypatch: pytest.MonkeyPatch, document: dict[str, object]
) -> None:
    calls = mock_provider(monkeypatch, document)
    result = open_meteo.fetch_forecast(POINT)

    (request,) = calls
    assert request.get_method() == "GET"
    url = urlsplit(request.full_url)
    assert (url.scheme, url.netloc, url.path) == (
        "https",
        "api.open-meteo.com",
        "/v1/forecast",
    )
    query = parse_qs(url.query)
    current = query.pop("current")[0].split(",")
    hourly = query.pop("hourly")[0].split(",")
    assert set(current) == BASELINE.keys()
    assert set(hourly) == (BASELINE | EXTRAS).keys()
    assert query == {
        "latitude": ["52.3"],
        "longitude": ["5.1"],
        "models": [MODEL],
        "forecast_hours": ["49"],
        "past_hours": ["26"],
        "timezone": ["GMT"],
        "timeformat": ["unixtime"],
        "wind_speed_unit": ["kmh"],
        "temperature_unit": ["celsius"],
        "precipitation_unit": ["mm"],
    }

    assert result.provider == "Open-Meteo"
    assert result.model == MODEL
    assert result.requested_coordinates == POINT
    assert result.grid_coordinates == Coordinates(52.304, 5.104)
    assert result.retrieved_at == NOW
    assert result.model_initialized_at is None
    assert result.model_published_at is None
    assert result.current.valid_at == HOUR + timedelta(minutes=30)
    assert result.current.interval == timedelta(minutes=15)
    assert result.current.wind_gust_aggregation is Aggregation.INTERPOLATED_HOURLY_MAX
    assert result.current.values[WeatherVariable.WEATHER_CODE] == 123
    assert result.current.values[WeatherVariable.PRECIPITATION] == 0
    assert [sample.valid_at for sample in result.hourly] == [
        HOUR + timedelta(hours=i) for i in range(1, 49)
    ]
    first = result.hourly[0]
    assert first.valid_at.tzinfo is UTC
    assert first.interval == timedelta(hours=1)
    assert first.values[WeatherVariable.PRESSURE_MSL] == 1015.5
    assert WeatherVariable.DIFFUSE_IRRADIANCE.unit == "W/m²"
    assert WeatherVariable.DIFFUSE_IRRADIANCE.aggregation is Aggregation.PRECEDING_MEAN
    assert WeatherVariable.PRECIPITATION.aggregation is Aggregation.PRECEDING_SUM


def test_earlier_hours_of_the_day_come_from_the_same_single_request(
    monkeypatch: pytest.MonkeyPatch, document: dict[str, object]
) -> None:
    calls = mock_provider(monkeypatch, document)
    result = open_meteo.fetch_forecast(POINT)

    assert len(calls) == 1
    assert [sample.valid_at for sample in result.earlier] == [
        HOUR + timedelta(hours=i) for i in range(-26, 1)
    ]
    assert [sample.valid_at for sample in result.hourly][0] == HOUR + timedelta(hours=1)
    assert len(result.hourly) == 48  # the future window is unchanged


def test_null_missing_and_undefined_columns_stay_missing(
    monkeypatch: pytest.MonkeyPatch, document: dict[str, object]
) -> None:
    section(document, "current")["temperature_2m"] = None
    section(document, "current").pop("relative_humidity_2m")
    section(document, "hourly").pop("cloud_cover_high")
    section(document, "hourly_units").pop("cloud_cover_high")
    section(document, "hourly")["dew_point_2m"] = [None] * 75
    section(document, "hourly_units")["dew_point_2m"] = "undefined"
    section(document, "hourly")["weather_code"] = [*([None] * 27), 0, *([123] * 47)]
    mock_provider(monkeypatch, document)
    result = open_meteo.fetch_forecast(POINT)

    assert result.current.values[WeatherVariable.TEMPERATURE] is None
    assert result.current.values[WeatherVariable.RELATIVE_HUMIDITY] is None
    assert result.hourly[0].values[WeatherVariable.DEW_POINT] is None
    assert result.hourly[0].values[WeatherVariable.HIGH_CLOUD_COVER] is None
    assert result.hourly[0].values[WeatherVariable.WEATHER_CODE] == 0
    assert result.hourly[1].values[WeatherVariable.WEATHER_CODE] == 123


def test_freshness_allows_publication_delay_across_an_hour_boundary(
    monkeypatch: pytest.MonkeyPatch, document: dict[str, object]
) -> None:
    retrieved_at = HOUR + timedelta(hours=1)
    calls = mock_provider(monkeypatch, document, retrieved_at=retrieved_at)

    result = open_meteo.fetch_forecast(POINT)

    assert len(calls) == 1
    assert result.retrieved_at == retrieved_at
    assert result.current.valid_at == retrieved_at - timedelta(minutes=30)
    assert result.hourly[0].valid_at == retrieved_at
    assert result.hourly[-1].valid_at == HOUR + timedelta(hours=48)
    assert len(result.hourly) == 48
    assert result.model_initialized_at is None
    assert result.model_published_at is None


def test_cli_marks_elapsed_hour_when_provider_publication_crosses_hour_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    document: dict[str, object],
) -> None:
    config = tmp_path / "household.local.toml"
    config.write_text(HOME + MANUAL, encoding="utf-8")
    section(document, "current")["time"] = int(
        (HOUR + timedelta(minutes=45)).timestamp()
    )
    mock_provider(monkeypatch, document, retrieved_at=HOUR + timedelta(minutes=65))

    assert weather_forecast.main([str(config), "--all-hours"]) == 0

    output = capsys.readouterr()
    assert output.err == ""
    assert "Hourly forecast · 48 of 48 hours" in output.out
    assert "2026-10-25 02:00 +0200 (elapsed)" in output.out
    assert "2026-10-25 02:00 +0100  temperature" in output.out
    assert output.out.count("(elapsed)") == 1


@pytest.mark.parametrize(
    ("retrieved_at", "diagnostic"),
    [
        pytest.param(HOUR + timedelta(hours=48), "window has expired", id="expired"),
        pytest.param(HOUR + timedelta(hours=24), "too old", id="old-current"),
        pytest.param(
            HOUR + timedelta(hours=1, seconds=1), "too old", id="past-tolerance"
        ),
        pytest.param(
            HOUR + timedelta(minutes=29, seconds=59), "in the future", id="future"
        ),
    ],
)
def test_cli_rejects_forecast_outside_freshness_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    document: dict[str, object],
    retrieved_at: datetime,
    diagnostic: str,
) -> None:
    config = tmp_path / "household.local.toml"
    config.write_text(HOME + MANUAL, encoding="utf-8")
    calls = mock_provider(monkeypatch, document, retrieved_at=retrieved_at)

    assert weather_forecast.main([str(config)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert diagnostic in captured.err
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("block", "key", "invalid"),
    [
        ("hourly_units", "temperature_2m", "°F"),
        ("hourly_units", "temperature_2m", "undefined"),
        ("hourly_units", "time", "iso8601"),
        ("hourly", "time", [0] * 75),
        ("hourly", "time", []),
        ("hourly", "temperature_2m", [1] * 74),
        ("hourly", "precipitation", [True] * 75),
        ("hourly", "wind_speed_10m", [float("inf")] * 75),
        ("current_units", "interval", "minutes"),
        ("current", "interval", 60),
        ("current", "time", "2026-10-24T23:30"),
        ("current", "time", 10**30),
        ("current", "time", int(HOUR.timestamp()) + 1),
        ("current", "weather_code", 4.5),
    ],
)
def test_invalid_response(
    monkeypatch: pytest.MonkeyPatch,
    document: dict[str, object],
    block: str,
    key: str,
    invalid: object,
) -> None:
    section(document, block)[key] = invalid
    mock_provider(monkeypatch, document)
    with pytest.raises(open_meteo.WeatherProviderError, match="invalid or incomplete"):
        open_meteo.fetch_forecast(POINT)


@pytest.mark.parametrize("reply", [b"private payload", b" " * (257 * 1024), []])
def test_bad_bodies_are_rejected(
    monkeypatch: pytest.MonkeyPatch, reply: object
) -> None:
    mock_provider(monkeypatch, reply)
    with pytest.raises(open_meteo.WeatherProviderError, match="invalid or incomplete"):
        open_meteo.fetch_forecast(POINT)


def test_cli_uses_manual_then_cached_coordinates_and_shows_dst(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    document: dict[str, object],
) -> None:
    config = tmp_path / "household.local.toml"
    config.write_text(HOME + ADDRESS + MANUAL)
    cached = Coordinates(52.1, 5.2)
    save_resolution(
        config,
        DutchAddress("1234ZX", 27),
        ResolvedAddress("Test", NOW, coordinates=cached),
    )
    section(document, "current")["temperature_2m"] = None
    calls = mock_provider(monkeypatch, document)
    assert weather_forecast.main([str(config)]) == 0
    default = capsys.readouterr().out
    assert "Current model-derived conditions" in default
    assert "2026-10-25 02:00 +0200" in default
    assert "2026-10-25 02:00 +0100" in default
    assert "unavailable" in default
    assert "code 123" in default
    attribution = (
        "Weather data by Open-Meteo (https://open-meteo.com/) using KNMI model data."
    )
    assert attribution in default.splitlines()
    assert MODEL in default
    assert "52.3" not in default

    config.write_text(HOME + ADDRESS)
    assert weather_forecast.main([str(config), "--all-hours"]) == 0
    full = capsys.readouterr().out
    assert "2026-10-27 00:00 +0100" in full
    assert "2026-10-27 00:00 +0100" not in default
    assert [parse_qs(urlsplit(req.full_url).query)["latitude"] for req in calls] == [
        ["52.3"],
        ["52.1"],
    ]


def test_cli_missing_coordinates_makes_no_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "household.local.toml"
    config.write_text(HOME + ADDRESS)
    calls = mock_provider(monkeypatch, AssertionError("Unexpected provider call"))
    assert weather_forecast.main([str(config)]) == 2
    assert "coordinates" in capsys.readouterr().err
    assert calls == []


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (URLError("private URL at 52.3 5.1"), "unavailable"),
        (TimeoutError("private URL"), "unavailable"),
        (
            HTTPError("private URL", 400, "private payload", Message(), None),
            "model area",
        ),
        (
            HTTPError("private URL", 429, "private payload", Message(), None),
            "rate limit",
        ),
        (
            HTTPError("private URL", 503, "private payload", Message(), None),
            "unavailable",
        ),
    ],
)
def test_cli_provider_errors_omit_private_details_and_never_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure: Exception,
    message: str,
) -> None:
    config = tmp_path / "household.local.toml"
    config.write_text(HOME + MANUAL)
    calls = mock_provider(monkeypatch, failure)
    assert weather_forecast.main([str(config)]) == 1
    captured = capsys.readouterr()
    assert message in captured.err
    assert "private" not in captured.err
    assert "52.3" not in captured.err
    assert not captured.out
    assert len(calls) == 1
