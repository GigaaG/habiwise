import json
from collections.abc import Callable
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta
from email.message import Message
from io import BytesIO
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request

import pytest

from habiwise import wow, wow_cli
from habiwise.home import Coordinates
from habiwise.weather import WeatherVariable
from habiwise.weather_observations import (
    MeasurementInterval,
    MetadataOrigin,
    ObservationAggregation,
    ObservationQuality,
    ObservationVariable,
    StationClassification,
    StationIdentity,
)

_OFFICIAL = "00000000-0000-4000-8000-000000000001"
_COMMUNITY = "00000000-0000-4000-8000-000000000002"


def _feature(station_id: str = _OFFICIAL, *, official: bool = True) -> dict[str, Any]:
    return {
        "type": "Feature",
        "id": station_id,
        "geometry": {"type": "Point", "coordinates": [3.25, 50.75, 12.5]},
        "properties": {
            "site_id": station_id,
            "name": "Fictional test station",
            "isOfficial": official,
            "timestamp": "2026-01-02T09:10:00+00:00",
            "primary": {
                "dt": 0,
                "dpt": -2.5,
                "dws": 18.52,
                "dwd": 360,
                "drr": 1.25,
                "dra": 10.5,
                "dm": 1014.25,
                "dh": 92,
                "dsr": 250.5,
            },
        },
    }


def _bundle(*features: object) -> dict[str, object]:
    return {"type": "FeatureCollection", "features": list(features)}


@pytest.fixture
def serve(monkeypatch: pytest.MonkeyPatch) -> Callable[[object], list[Request]]:
    def install(payload: object) -> list[Request]:
        requests: list[Request] = []

        def open_snapshot(request: Request, *, timeout: float) -> BytesIO:
            assert timeout == 10
            requests.append(request)
            return BytesIO(json.dumps(payload).encode())

        monkeypatch.setattr(wow._OPENER, "open", open_snapshot)
        return requests

    return install


def test_bundled_snapshot(serve: Callable[[object], list[Request]]) -> None:
    community = _feature(_COMMUNITY, official=False)
    community["properties"]["timestamp"] = "2026-01-02T10:15:00+01:00"
    community["properties"]["primary"] = {
        "dt": -120,
        "dh": None,
        "drr": 0,
        "extension": 12,
    }
    requests = serve(_bundle(_feature(), community))
    result = wow.fetch_snapshot()

    (request,) = requests
    assert request.full_url == "https://wow.meteo.be/api/v2/observation"
    assert request.get_method() == "GET"
    assert request.data is None
    assert not request.has_header("Authorization")
    official, community_station = result.stations
    assert official.identity == StationIdentity("WOW", _OFFICIAL)
    assert official.classification is StationClassification.OFFICIAL
    assert community_station.identity.station_id == _COMMUNITY
    assert community_station.classification is StationClassification.COMMUNITY
    assert official.coordinates == Coordinates(latitude=50.75, longitude=3.25)
    assert official.elevation_m.value == 12.5
    assert official.elevation_m.origin is MetadataOrigin.REPORTED
    assert official.reporting_interval.origin is MetadataOrigin.UNKNOWN
    assert official.supported_variables.origin is MetadataOrigin.UNKNOWN
    assert result.received_features == 2
    assert result.missing_values == 7
    assert result.unsupported_values == 1
    assert result.invalid_values == 0

    first = {
        item.variable: item
        for item in result.observations
        if item.station == official.identity
    }
    second = {
        item.variable: item
        for item in result.observations
        if item.station == community_station.identity
    }
    assert {item.valid_at for item in first.values()} == {
        datetime(2026, 1, 2, 9, 10, tzinfo=UTC)
    }
    assert second[WeatherVariable.TEMPERATURE].valid_at == datetime(
        2026, 1, 2, 9, 15, tzinfo=UTC
    )
    assert second[WeatherVariable.TEMPERATURE].value == -120
    assert second[ObservationVariable.PRECIPITATION_INTENSITY].value == 0
    assert second[ObservationVariable.CUMULATIVE_PRECIPITATION].value is None
    assert second[WeatherVariable.RELATIVE_HUMIDITY].value is None
    assert (
        second[WeatherVariable.RELATIVE_HUMIDITY].quality is ObservationQuality.MISSING
    )
    assert {item.retrieved_at for item in result.observations} == {result.retrieved_at}
    assert all(item.quality is ObservationQuality.UNKNOWN for item in first.values())
    assert all(item.provider_quality_flags == () for item in result.observations)

    expected = {
        WeatherVariable.TEMPERATURE: (0, "°C"),
        WeatherVariable.DEW_POINT: (-2.5, "°C"),
        WeatherVariable.WIND_SPEED: (18.52, "km/h"),
        WeatherVariable.WIND_DIRECTION: (360, "°"),
        ObservationVariable.PRECIPITATION_INTENSITY: (1.25, "mm/h"),
        ObservationVariable.CUMULATIVE_PRECIPITATION: (10.5, "mm"),
        WeatherVariable.PRESSURE_MSL: (1014.25, "hPa"),
        WeatherVariable.RELATIVE_HUMIDITY: (92, "%"),
        ObservationVariable.SOLAR_IRRADIANCE: (250.5, "W/m²"),
    }
    assert {var: (item.value, item.unit) for var, item in first.items()} == expected
    for variable, item in first.items():
        if variable is ObservationVariable.CUMULATIVE_PRECIPITATION:
            assert item.aggregation is ObservationAggregation.CUMULATIVE
            assert item.interval is None
        else:
            assert item.aggregation is ObservationAggregation.MEAN
            assert item.interval == MeasurementInterval(
                start=item.valid_at,
                end=item.valid_at + timedelta(minutes=5),
                duration=timedelta(minutes=5),
            )
    with pytest.raises(FrozenInstanceError):
        setattr(result, "stations", ())


@pytest.mark.parametrize("bad_value", [True, "4.5", float("inf"), float("nan"), []])
def test_bad_value_is_isolated(
    serve: Callable[[object], list[Request]], bad_value: object
) -> None:
    feature = _feature()
    feature["properties"]["primary"]["dws"] = bad_value
    serve(_bundle(feature))
    result = wow.fetch_snapshot()
    assert len(result.stations) == 1
    assert len(result.observations) == 8
    assert result.invalid_values == 1
    assert result.missing_values == 0


@pytest.mark.parametrize(
    "invalid_geometry", [False, True], ids=["bad-time", "bad-geometry"]
)
def test_duplicate_ids_exclude_both_and_keep_unrelated_station(
    serve: Callable[[object], list[Request]],
    invalid_geometry: bool,
) -> None:
    duplicate = _feature()
    if invalid_geometry:
        duplicate["geometry"]["coordinates"] = [3, 91]
    else:
        duplicate["properties"]["timestamp"] = "invalid"
    serve(_bundle(_feature(), duplicate, _feature(_COMMUNITY)))
    result = wow.fetch_snapshot()
    assert [station.identity.station_id for station in result.stations] == [_COMMUNITY]
    assert result.duplicate_features == 2
    assert result.invalid_features == 0


@pytest.mark.parametrize(
    ("updates", "properties"),
    [
        ({"type": "Point"}, {}),
        ({"geometry": {"type": "LineString", "coordinates": [3, 51]}}, {}),
        ({"geometry": {"type": "Point", "coordinates": [3, 91]}}, {}),
        ({"geometry": {"type": "Point", "coordinates": [3, 51, True]}}, {}),
        ({"id": _COMMUNITY}, {}),
        ({}, {"site_id": ""}),
        ({}, {"name": None}),
    ],
)
def test_invalid_station_is_isolated(
    serve: Callable[[object], list[Request]],
    updates: dict[str, object],
    properties: dict[str, object],
) -> None:
    invalid = _feature()
    invalid.update(updates)
    invalid["properties"].update(properties)
    serve(_bundle(invalid, _feature(_COMMUNITY)))
    result = wow.fetch_snapshot()
    assert len(result.stations) == 1
    assert result.invalid_features == 1
    assert len(result.observations) == 9


@pytest.mark.parametrize(
    "properties",
    [
        {"timestamp": None},
        {"timestamp": "2026-01-02T10:15:00"},
        {"timestamp": "2026-01-02T10:15:00+01:85"},
        {"primary": None},
    ],
)
def test_station_without_usable_measurement_record(
    serve: Callable[[object], list[Request]], properties: dict[str, object]
) -> None:
    feature = _feature()
    feature["properties"].update(properties)
    feature["properties"]["isOfficial"] = "false"
    feature["geometry"]["coordinates"] = [3.25, 50.75]
    serve(_bundle(feature))
    result = wow.fetch_snapshot()
    (station,) = result.stations
    assert station.classification is StationClassification.UNKNOWN
    assert station.elevation_m.origin is MetadataOrigin.ABSENT
    assert result.unusable_measurement_records == 1
    assert result.observations == ()


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"features": []},
        {"type": "FeatureCollection", "features": {}},
        {**_bundle(), "crs": {}},
    ],
)
def test_malformed_envelope(
    serve: Callable[[object], list[Request]], payload: object
) -> None:
    serve(payload)
    with pytest.raises(wow.WowProviderError, match="invalid or unsupported"):
        wow.fetch_snapshot()


def test_empty_snapshot(serve: Callable[[object], list[Request]]) -> None:
    serve(_bundle())
    result = wow.fetch_snapshot()
    assert result.stations == ()
    assert result.observations == ()
    assert result.received_features == 0


@pytest.mark.parametrize(
    ("body", "message"),
    [(b"{", "invalid or unsupported"), (b"x" * 17, "size limit")],
)
def test_response_limits(
    monkeypatch: pytest.MonkeyPatch, body: bytes, message: str
) -> None:
    class Response(BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            assert size == 17
            return super().read(size)

    monkeypatch.setattr(wow, "_MAX_BYTES", 16)
    monkeypatch.setattr(wow._OPENER, "open", lambda *args, **kwargs: Response(body))
    with pytest.raises(wow.WowProviderError, match=message):
        wow.fetch_snapshot()


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (TimeoutError("secret"), "timed out"),
        (URLError(TimeoutError("secret")), "timed out"),
        (URLError("secret"), "unavailable"),
    ],
)
def test_transport_errors(
    monkeypatch: pytest.MonkeyPatch, error: Exception, message: str
) -> None:
    attempted: list[Request] = []

    def fail(request: Request, *, timeout: float) -> BytesIO:
        attempted.append(request)
        raise error

    monkeypatch.setattr(wow._OPENER, "open", fail)
    with pytest.raises(wow.WowProviderError, match=message) as caught:
        wow.fetch_snapshot()
    assert len(attempted) == 1
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize(
    ("status", "header", "message"),
    [
        (429, "120", "WOW's rate limit was reached. Retry after 120 seconds."),
        (
            429,
            "Wed, 21 Oct 2026 07:28:00 GMT",
            "WOW's rate limit was reached. Retry after Wed, 21 Oct 2026 07:28:00 GMT.",
        ),
        (429, "120\x1b[2J", "WOW's rate limit was reached."),
        (302, None, "WOW returned an unexpected redirect."),
        (403, None, "WOW returned HTTP 403."),
        (503, None, "WOW returned HTTP 503."),
    ],
)
def test_http_errors(
    monkeypatch: pytest.MonkeyPatch, status: int, header: str | None, message: str
) -> None:
    headers = Message()
    if header is not None:
        headers["Retry-After"] = header
    attempted: list[Request] = []
    response_body = BytesIO(b"private provider response")

    def fail(request: Request, *, timeout: float) -> BytesIO:
        attempted.append(request)
        raise HTTPError(
            request.full_url, status, "private reason", headers, response_body
        )

    monkeypatch.setattr(wow._OPENER, "open", fail)
    with pytest.raises(wow.WowProviderError) as caught:
        wow.fetch_snapshot()
    assert str(caught.value) == message
    assert len(attempted) == 1
    assert response_body.closed


@pytest.mark.parametrize("station_option", [False, True])
def test_cli_summary_and_safe_inspection(
    serve: Callable[[object], list[Request]],
    capsys: pytest.CaptureFixture[str],
    station_option: bool,
) -> None:
    bad_text = "record\x1b[2J\n\u202e"
    feature = _feature(bad_text)
    feature["properties"]["name"] = bad_text
    requests = serve(_bundle(feature))

    assert wow_cli.main(["--station", bad_text] if station_option else []) == 0
    assert len(requests) == 1
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "WOW" in captured.out and "KNMI" in captured.out and "KMI" in captured.out
    assert "1 official" in captured.out and "0 community" in captured.out
    assert "9 normalized observations" in captured.out
    assert "temperature (°C) 1/1" in captured.out
    assert "2026-01-02T09:10:00Z" in captured.out
    assert ("Selected station" in captured.out) is station_option
    assert "record\x1b" not in captured.out
    assert "\x1b" not in captured.out and "\u202e" not in captured.out
    assert "50.75" not in captured.out and "3.25" not in captured.out


def test_cli_absent_station_uses_only_snapshot(
    serve: Callable[[object], list[Request]], capsys: pytest.CaptureFixture[str]
) -> None:
    requests = serve(_bundle())
    assert wow_cli.main(["--station", "unknown\x1b[2J"]) == 1
    assert len(requests) == 1
    captured = capsys.readouterr()
    assert "No measurement values available." in captured.out
    assert "The requested station is absent from this snapshot." in captured.err
    assert "\x1b" not in captured.err


def test_cli_provider_error_is_safe(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(request: Request, *, timeout: float) -> BytesIO:
        raise URLError("private\x1b[2J")

    monkeypatch.setattr(wow._OPENER, "open", fail)
    assert wow_cli.main([]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "WOW is unavailable.\n"


def test_bucket_starts_use_retrieval_cutoff_and_preserve_nominal_end(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    retrieved_at = datetime(2026, 1, 2, 9, 10, tzinfo=UTC)
    on_time = _feature()
    on_time["properties"]["timestamp"] = "2026-01-02T10:10:00+01:00"
    future = _feature("private-station-marker", official=False)
    future["properties"]["timestamp"] = "2026-01-02T10:10:00.000001+01:00"
    future["properties"]["primary"]["extension"] = "private-payload-marker"
    monkeypatch.setattr(
        wow, "_request", lambda: (_bundle(on_time, future), retrieved_at)
    )

    result = wow.fetch_snapshot()
    assert len(result.stations) == 2
    assert result.unusable_measurement_records == 1
    assert len(result.observations) == 9
    assert {item.station.station_id for item in result.observations} == {_OFFICIAL}
    assert {item.valid_at for item in result.observations} == {retrieved_at}
    for item in result.observations:
        if item.variable is ObservationVariable.CUMULATIVE_PRECIPITATION:
            assert item.interval is None
        else:
            assert item.interval == MeasurementInterval(
                retrieved_at, retrieved_at + timedelta(minutes=5), timedelta(minutes=5)
            )

    assert wow_cli.main([]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "1 stations with unusable measurement records" in captured.out
    for marker in ("private-station-marker", "private-payload-marker", ".000001"):
        assert marker not in captured.out
