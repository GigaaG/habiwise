import io
import json
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.message import Message
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request

import pytest

from habiwise import (
    knmi_edr,
    knmi_refresh,
    observation_archive_cli,
    weather_observations_cli,
)
from habiwise.observation_archive import ObservationArchive
from habiwise.provider_refresh import AcquisitionFailure
from habiwise.weather import WeatherVariable
from habiwise.weather_observations import (
    MeasurementInterval,
    MetadataOrigin,
    ObservationAggregation,
    ObservationQuality,
    ObservationVariable,
    ObservedVariable,
    StationClassification,
)

type Payload = dict[str, Any] | bytes | Exception
type InstallOpener = Callable[[Payload], list[tuple[Request, int]]]

STATION = "0-528-0-06123"
KEY = "fictional-test-key"
NOW = datetime(2026, 12, 14, 14, tzinfo=UTC)


@pytest.fixture
def catalogue() -> dict[str, Any]:
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": STATION,
                "geometry": {"type": "Point", "coordinates": [5.1, 52.3]},
                "properties": {
                    "name": "Example Station",
                    "height_above_mean_sea_level": -1.5,
                },
            },
            {
                "type": "Feature",
                "id": "different-id",
                "geometry": {"type": "Point", "coordinates": [-63.2, 17.6]},
                "properties": {"name": "Example Island"},
            },
        ],
    }


def parameter(name: str, unit: str, method: str, duration: str) -> dict[str, Any]:
    return {
        "type": "Parameter",
        "observedProperty": {"id": f"https://vocab.nerc.ac.uk/standard_name/{name}/"},
        "unit": {"symbol": {"value": unit}},
        "measurementType": {"method": method, "duration": duration},
    }


@pytest.fixture
def coverage() -> dict[str, Any]:
    return {
        "type": "CoverageCollection",
        "domainType": "PointSeries",
        "parameters": {
            "ta": parameter("air_temperature", "°C", "mean", "-PT1M"),
            "ff": parameter("wind_speed", "m/s", "mean", "-PT10M"),
        },
        "referencing": [
            {
                "coordinates": ["y", "x"],
                "system": {
                    "type": "GeographicCRS",
                    "id": "http://www.opengis.net/def/crs/EPSG/0/4326",
                },
            },
            {
                "coordinates": ["t"],
                "system": {"type": "TemporalRS", "calendar": "Gregorian"},
            },
        ],
        "coverages": [
            {
                "type": "Coverage",
                "eumetnet:locationId": STATION,
                "domain": {
                    "type": "Domain",
                    "domainType": "PointSeries",
                    "axes": {
                        "x": {"values": [5.1]},
                        "y": {"values": [52.3]},
                        "t": {
                            "values": [
                                "2026-12-14T13:10:00Z",
                                "2026-12-14T14:20:00+01:00",
                            ]
                        },
                    },
                },
                "ranges": {
                    name: {
                        "type": "NdArray",
                        "dataType": "float",
                        "axisNames": ["t", "y", "x"],
                        "shape": [2, 1, 1],
                        "values": values,
                    }
                    for name, values in {"ta": [0, None], "ff": [2, 5]}.items()
                },
            }
        ],
    }


@pytest.fixture
def opener(monkeypatch: pytest.MonkeyPatch) -> InstallOpener:
    monkeypatch.setenv(knmi_edr.API_KEY_ENV, KEY)
    monkeypatch.setattr(knmi_edr, "_utc_now", lambda: NOW)

    def install(payload: Payload) -> list[tuple[Request, int]]:
        def open_request(request: Request, *, timeout: int) -> io.BytesIO:
            records.append((request, timeout))
            if isinstance(payload, Exception):
                raise payload
            data = (
                payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            )
            return io.BytesIO(data)

        records: list[tuple[Request, int]] = []
        monkeypatch.setattr(knmi_edr._OPENER, "open", open_request)
        return records

    return install


def test_catalogue_preserves_ids_and_reports_only_available_metadata(
    catalogue: dict[str, Any], opener: InstallOpener
) -> None:
    calls = opener(catalogue)
    first, second = knmi_edr.list_stations()
    request, timeout = calls[0]
    assert request.get_header("Authorization") == KEY
    assert KEY not in request.full_url
    assert request.full_url.endswith(
        "/10-minute-in-situ-meteorological-observations/locations"
    )
    assert timeout > 0
    assert first.identity.station_id == STATION
    assert first.display_name == "Example Station"
    assert (first.coordinates.latitude, first.coordinates.longitude) == (52.3, 5.1)
    assert first.classification is StationClassification.OFFICIAL
    assert first.elevation_m.value == -1.5
    assert first.elevation_m.origin is MetadataOrigin.REPORTED
    assert first.supported_variables.origin is MetadataOrigin.UNKNOWN
    assert first.country_code.origin is MetadataOrigin.UNKNOWN
    assert second.elevation_m.value is None


def test_historical_request_uses_exact_ticks_and_preserves_normalization(
    coverage: dict[str, Any],
    opener: InstallOpener,
) -> None:
    calls = opener(coverage)
    result = knmi_edr.fetch_history(
        STATION,
        datetime.fromisoformat("2026-12-14T14:00:00+01:00"),
        datetime.fromisoformat("2026-12-14T13:30:00Z"),
        parameters=("ta", "ff", "rh"),
    )
    query = parse_qs(urlsplit(calls[0][0].full_url).query)
    assert query == {
        "datetime": ["2026-12-14T13:00:00Z/2026-12-14T13:20:00Z"],
        "parameter-name": ["ta,ff,rh"],
    }
    first, wind, missing, _ = result.observations
    assert first.value == 0 and wind.value == 7.2
    assert first.interval == MeasurementInterval(
        first.valid_at - timedelta(minutes=1), first.valid_at, timedelta(minutes=1)
    )
    assert first.retrieved_at == NOW
    assert missing.quality is ObservationQuality.MISSING
    assert missing.valid_at == datetime(2026, 12, 14, 13, 20, tzinfo=UTC)
    assert result.unavailable_parameters == ("rh",)
    assert result.reported_times == 2


def test_closed_tick_request_reaches_the_newest_published_validity(
    coverage: dict[str, Any], opener: InstallOpener
) -> None:
    calls = opener(coverage)
    result = knmi_edr.fetch_ticks(
        STATION,
        datetime(2026, 12, 14, 13, 10, tzinfo=UTC),
        datetime(2026, 12, 14, 13, 20, tzinfo=UTC),
        parameters=("ta", "ff"),
    )
    query = parse_qs(urlsplit(calls[0][0].full_url).query)
    assert query["datetime"] == ["2026-12-14T13:10:00Z/2026-12-14T13:20:00Z"]
    assert result.reported == (
        datetime(2026, 12, 14, 13, 10, tzinfo=UTC),
        datetime(2026, 12, 14, 13, 20, tzinfo=UTC),
    )
    # The latest validity has an exclusive historical end in the future.
    calls = opener({"type": "CoverageCollection", "coverages": []})
    with pytest.raises(knmi_edr.KnmiConfigurationError):
        knmi_edr.fetch_history(
            STATION, NOW, NOW + knmi_edr.HISTORY_STEP, parameters=("ta",)
        )
    empty = knmi_edr.fetch_ticks(STATION, NOW, NOW, parameters=("ta",))
    assert parse_qs(urlsplit(calls[0][0].full_url).query)["datetime"] == [
        "2026-12-14T14:00:00Z"
    ]
    assert (empty.observations, empty.reported) == ((), ())


@pytest.mark.parametrize(
    ("first", "last"),
    [
        (NOW, NOW + timedelta(minutes=10)),
        (NOW - timedelta(minutes=5), NOW),
        (NOW - timedelta(hours=12), NOW),
        (NOW, NOW - timedelta(minutes=10)),
        (NOW.replace(tzinfo=None), NOW),
    ],
)
def test_closed_tick_request_rejects_future_unaligned_or_oversized_ranges(
    opener: InstallOpener, first: datetime, last: datetime
) -> None:
    calls = opener({"type": "CoverageCollection", "coverages": []})
    with pytest.raises(knmi_edr.KnmiConfigurationError):
        knmi_edr.fetch_ticks(STATION, first, last, parameters=("ta",))
    assert calls == []


@pytest.mark.parametrize(
    "partial",
    [{"links": [{"rel": "next"}]}, {"numberMatched": 2}, {"numberReturned": 2}],
)
def test_historical_request_rejects_explicit_partial_response(
    partial: dict[str, Any],
    coverage: dict[str, Any],
    opener: InstallOpener,
) -> None:
    opener(coverage | partial)
    with pytest.raises(knmi_edr.KnmiProviderError, match="invalid or unsupported"):
        knmi_edr.fetch_history(
            STATION,
            datetime.fromisoformat("2026-12-14T13:00:00Z"),
            datetime.fromisoformat("2026-12-14T13:30:00Z"),
            parameters=("ta", "ff"),
        )


@pytest.mark.parametrize("response_status", [200, 206])
def test_historical_request_rejects_incomplete_http_body(
    response_status: int,
    monkeypatch: pytest.MonkeyPatch,
    opener: InstallOpener,
) -> None:
    body = b'{"type":"CoverageCollection","coverages":[]}'
    opener(body)

    class Response(io.BytesIO):
        headers = {"Content-Length": str(len(body) + (response_status == 200))}
        status = response_status

    response = Response(body)
    monkeypatch.setattr(knmi_edr._OPENER, "open", lambda *_args, **_kwargs: response)
    with pytest.raises(knmi_edr.KnmiProviderError, match="invalid or unsupported"):
        knmi_edr.fetch_history(
            STATION, NOW - timedelta(minutes=10), NOW, parameters=("ta",)
        )


def test_request_and_normalization(
    coverage: dict[str, Any], opener: InstallOpener
) -> None:
    calls = opener(coverage)
    result = knmi_edr.fetch_observations(STATION, hours=2, parameters=("ta", "ff"))
    [(request, _)] = calls
    url = urlsplit(request.full_url)
    assert url.path.endswith(f"/locations/{STATION}")
    assert parse_qs(url.query) == {
        "datetime": ["2026-12-14T12:00:00Z/2026-12-14T14:00:00Z"],
        "parameter-name": ["ta,ff"],
    }
    assert result.coordinates is not None
    assert result.coordinates.latitude == 52.3
    assert result.retrieved_at == NOW
    temperature, wind, missing, second_wind = result.observations
    assert temperature.value == 0
    assert temperature.variable is WeatherVariable.TEMPERATURE
    assert temperature.interval is not None
    assert temperature.interval.duration == timedelta(minutes=1)
    assert temperature.interval.end == temperature.valid_at
    assert temperature.quality is ObservationQuality.UNKNOWN
    assert wind.value == pytest.approx(7.2)
    assert wind.unit == "km/h"
    assert wind.interval is not None
    assert wind.interval.duration == timedelta(minutes=10)
    assert wind.aggregation is ObservationAggregation.MEAN
    assert missing.value is None
    assert missing.quality is ObservationQuality.MISSING
    assert second_wind.valid_at == datetime(2026, 12, 14, 13, 20, tzinfo=UTC)
    assert second_wind.retrieved_at == NOW


def test_missing_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(knmi_edr.API_KEY_ENV, raising=False)
    with pytest.raises(knmi_edr.KnmiConfigurationError, match=knmi_edr.API_KEY_ENV):
        knmi_edr.list_stations()


def test_refresh_cli_fetches_only_one_bounded_location_and_replays_offline(
    tmp_path: Path,
    coverage: dict[str, Any],
    opener: InstallOpener,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(observation_archive_cli, "_utc_now", lambda: NOW)
    coverage["coverages"][0]["domain"]["axes"]["t"]["values"][0] = (
        "2026-12-14T13:50:00Z"
    )
    coverage["coverages"][0]["domain"]["axes"]["t"]["values"][1] = (
        "2026-12-14T14:00:00Z"
    )
    calls = opener(coverage)
    path = tmp_path / "weather.sqlite3"
    base = ["--database", str(path)]
    selection = ["--station", STATION, "--parameters", "ta,ff"]

    assert observation_archive_cli.main(base + ["init"]) == 0
    assert observation_archive_cli.main(base + ["refresh-knmi"] + selection) == 0
    assert calls == []
    assert (
        observation_archive_cli.main(base + ["refresh-knmi", "--execute"] + selection)
        == 0
    )
    first = capsys.readouterr().out
    assert (
        "Provider requests  1" in first and "decision stored  freshness fresh" in first
    )
    [(request, _)] = calls
    url = urlsplit(request.full_url)
    assert url.path.endswith(f"/locations/{STATION}")
    assert parse_qs(url.query) == {
        "datetime": ["2026-12-14T13:00:00Z/2026-12-14T14:00:00Z"],
        "parameter-name": ["ff,ta"],
    }
    assert (
        observation_archive_cli.main(base + ["refresh-knmi", "--execute"] + selection)
        == 0
    )
    assert observation_archive_cli.main(base + ["refresh-status"] + selection) == 0
    assert len(calls) == 1
    assert capsys.readouterr().out.count("Provider requests  0") == 2
    assert ObservationArchive(path).lightweight_stats().observations == 4


@pytest.mark.parametrize(
    ("body", "reason", "source_wide"),
    [
        (TimeoutError(KEY), "timeout", True),
        (URLError(KEY), "network-error", True),
        (b'{"private":', "invalid-response", False),
        (
            {"type": "CoverageCollection", "coverages": [], "links": [{"rel": "next"}]},
            "invalid-response",
            False,
        ),
    ],
)
def test_refresh_classifies_transport_and_invalid_response_failures(
    opener: InstallOpener, body: Payload, reason: str, source_wide: bool
) -> None:
    calls = opener(body)
    (scope,) = knmi_refresh.scopes([STATION], ["ta"])
    with pytest.raises(AcquisitionFailure, match=reason) as error:
        knmi_refresh.acquire(scope)
    assert error.value.source_wide is source_wide
    assert KEY not in str(error.value)
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("code", "header", "reason", "retry"),
    [
        (400, None, "invalid-scope", None),
        (404, None, "http-error", None),
        (401, None, "credentials-rejected", None),
        (403, None, "access-denied", None),
        (503, "120", "server-error", timedelta(minutes=2)),
        (429, "1200", "rate-limited", timedelta(minutes=20)),
        (
            403,
            "Mon, 14 Dec 2026 14:30:00 GMT",
            "rate-limited",
            NOW + timedelta(minutes=30),
        ),
        (429, KEY, "rate-limited", None),
    ],
)
def test_refresh_uses_structured_http_failures_and_safe_retry_after(
    opener: InstallOpener,
    code: int,
    header: str | None,
    reason: str,
    retry: datetime | timedelta | None,
) -> None:
    headers = Message()
    if header is not None:
        headers["Retry-After"] = header
    calls = opener(
        HTTPError(f"https://example.invalid/{KEY}", code, KEY, headers, io.BytesIO())
    )
    (scope,) = knmi_refresh.scopes([STATION], ["ta"])
    with pytest.raises(AcquisitionFailure, match=reason) as error:
        knmi_refresh.acquire(scope)
    assert error.value.source_wide is (code not in (400, 404))
    assert error.value.permanent_scope is (code == 400)
    assert error.value.retry_after == retry
    assert KEY not in str(error.value)
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("code", "retry_after", "message"),
    [
        (302, None, "redirect"),
        (401, None, "credentials"),
        (403, None, "access"),
        (403, "120", "rate limit.*120"),
        (429, "60", "rate limit.*60"),
        (429, "Mon, 14 Dec 2026 14:02:00 GMT", "rate limit.*14:02:00 GMT"),
        (429, KEY, "rate limit"),
    ],
)
def test_http_errors_are_sanitized(
    opener: InstallOpener, code: int, retry_after: str | None, message: str
) -> None:
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    error = HTTPError(
        f"https://example.invalid/{KEY}", code, KEY, headers, io.BytesIO(KEY.encode())
    )
    calls = opener(error)
    with pytest.raises(knmi_edr.KnmiProviderError, match=message) as caught:
        knmi_edr.list_stations()
    assert KEY not in str(caught.value)
    assert len(calls) == 1


@pytest.mark.parametrize(
    "body", [b'{"incomplete":', b'{"type": "FeatureCollection", "features": [true]}']
)
def test_invalid_catalogue_body(opener: InstallOpener, body: bytes) -> None:
    opener(body)
    with pytest.raises(knmi_edr.KnmiProviderError, match="invalid"):
        knmi_edr.list_stations()


@pytest.mark.parametrize(
    "mutation", ["shape", "short values", "wrong station", "future", "unit"]
)
def test_invalid_observation_body(
    coverage: dict[str, Any], opener: InstallOpener, mutation: str
) -> None:
    item = coverage["coverages"][0]
    if mutation == "shape":
        item["ranges"]["ta"]["shape"] = [1, 2, 1]
    elif mutation == "short values":
        item["ranges"]["ta"]["values"].pop()
    elif mutation == "wrong station":
        item["eumetnet:locationId"] = "different-id"
    elif mutation == "future":
        item["domain"]["axes"]["t"]["values"][1] = "2026-12-14T14:10:00Z"
    else:
        coverage["parameters"]["ff"]["unit"]["symbol"]["value"] = "kg"
    opener(coverage)
    with pytest.raises(knmi_edr.KnmiProviderError, match="invalid"):
        knmi_edr.fetch_observations(STATION, parameters=("ta", "ff"))


@pytest.mark.parametrize("at_retrieval", [True, False])
def test_query_window_and_retrieval_apply_to_validity(
    coverage: dict[str, Any],
    opener: InstallOpener,
    monkeypatch: pytest.MonkeyPatch,
    at_retrieval: bool,
) -> None:
    start = NOW - timedelta(hours=2)
    latest = NOW - timedelta(minutes=40)
    retrieval = latest if at_retrieval else latest - timedelta(microseconds=1)
    times = iter((NOW, retrieval))
    monkeypatch.setattr(knmi_edr, "_utc_now", lambda: next(times))
    coverage["coverages"][0]["domain"]["axes"]["t"]["values"][0] = start.isoformat()
    opener(coverage)

    if not at_retrieval:
        with pytest.raises(knmi_edr.KnmiProviderError) as error:
            knmi_edr.fetch_observations(STATION, parameters=("ta", "ff"))
        assert str(error.value) == "KNMI returned an invalid or unsupported response."
        return

    result = knmi_edr.fetch_observations(STATION, parameters=("ta", "ff"))
    first, *_, last = result.observations
    assert first.interval == MeasurementInterval(
        start - timedelta(minutes=1), start, timedelta(minutes=1)
    )
    assert last.valid_at == last.retrieved_at == latest


@pytest.mark.parametrize(
    "instant",
    [
        "2026-12-14T13:20:00Z",
        "2026-12-14T13:20:00.000000+00:00",
        "2026-12-14T14:20:00+01:00",
        "2026-12-15T13:19:00+23:59",
        "2026-12-13T13:21:00-23:59",
    ],
)
def test_supported_offsets_normalize_to_utc(
    coverage: dict[str, Any], opener: InstallOpener, instant: str
) -> None:
    coverage["coverages"][0]["domain"]["axes"]["t"]["values"][1] = instant
    opener(coverage)

    result = knmi_edr.fetch_observations(STATION, parameters=("ta", "ff"))

    valid_at = result.observations[-1].valid_at
    assert valid_at == datetime(2026, 12, 14, 13, 20, tzinfo=UTC)
    assert valid_at.tzinfo is UTC


@pytest.mark.parametrize(
    "offset", ["+00:60", "-00:60", "+24:00", "-24:00", "+0100", ""]
)
def test_malformed_offsets_are_rejected(
    coverage: dict[str, Any], opener: InstallOpener, offset: str
) -> None:
    coverage["coverages"][0]["domain"]["axes"]["t"]["values"][1] = (
        f"2026-12-14T13:00:00{offset}"
    )
    opener(coverage)

    with pytest.raises(knmi_edr.KnmiProviderError, match="invalid"):
        knmi_edr.fetch_observations(STATION, parameters=("ta", "ff"))


def test_cli_lists_stations(
    catalogue: dict[str, Any], opener: InstallOpener, capsys: pytest.CaptureFixture[str]
) -> None:
    opener(catalogue)
    assert weather_observations_cli.main(["--list-stations"]) == 0
    output = capsys.readouterr().out
    assert STATION in output
    assert "Example Station" in output
    assert "-1.5 m" in output
    assert "5.1" not in output
    assert "52.3" not in output


def test_cli_labels_old_window_and_missing_values(
    coverage: dict[str, Any], opener: InstallOpener, capsys: pytest.CaptureFixture[str]
) -> None:
    opener(coverage)
    assert (
        weather_observations_cli.main(["--station", STATION, "--parameters", "ta,ff"])
        == 0
    )
    output = capsys.readouterr().out
    assert "KNMI" in output
    assert "stale" in output
    assert "missing" in output
    assert "2026-12-14T14:00:00Z" in output
    assert "wind speed  7.2 km/h" in output
    assert "5.1" not in output
    assert "52.3" not in output
    assert KEY not in output


def test_bounded_read_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(knmi_edr.API_KEY_ENV, KEY)
    monkeypatch.setattr(knmi_edr, "_MAX_BYTES", 16)

    class OversizedResponse(io.BytesIO):
        def read(self, size: int | None = -1, /) -> bytes:
            assert size == 17
            return b"x" * size

    def open_response(request: Request, *, timeout: int) -> OversizedResponse:
        assert timeout == 10
        return OversizedResponse()

    monkeypatch.setattr(knmi_edr._OPENER, "open", open_response)
    with pytest.raises(knmi_edr.KnmiProviderError, match="size limit"):
        knmi_edr.list_stations()

    def time_out(request: Request, *, timeout: int) -> io.BytesIO:
        raise TimeoutError(KEY)

    monkeypatch.setattr(knmi_edr._OPENER, "open", time_out)
    with pytest.raises(knmi_edr.KnmiProviderError, match="timed out") as caught:
        knmi_edr.list_stations()
    assert KEY not in str(caught.value)


def test_absent_range_and_empty_response(
    coverage: dict[str, Any], opener: InstallOpener
) -> None:
    del coverage["coverages"][0]["ranges"]["ff"]
    opener(coverage)
    result = knmi_edr.fetch_observations(STATION, parameters=("ta", "ff"))
    assert len(result.observations) == 2
    assert result.unavailable_parameters == ("ff",)
    opener({"type": "CoverageCollection", "coverages": []})
    result = knmi_edr.fetch_observations(STATION, parameters=("ta", "ff"))
    assert result.observations == ()
    assert result.unavailable_parameters == ("ta", "ff")
    assert result.retrieved_at == NOW


@pytest.mark.parametrize("arguments", [["--list-stations"], ["--station", STATION]])
def test_cli_reports_http_404_without_printing_provider_error(
    opener: InstallOpener, capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    calls = opener(
        HTTPError(
            "https://example.invalid", 404, KEY, Message(), io.BytesIO(KEY.encode())
        )
    )
    assert weather_observations_cli.main(arguments) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "HTTP 404" in output.err
    assert KEY not in output.err
    assert len(calls) == 1


@pytest.mark.parametrize(
    "pagination",
    [
        {"links": [{"rel": "next", "href": "https://example.invalid/next"}]},
        {"numberMatched": 10},
    ],
)
def test_catalogue_rejects_an_advertised_partial_page(
    catalogue: dict[str, Any], opener: InstallOpener, pagination: dict[str, object]
) -> None:
    calls = opener(catalogue | pagination)
    with pytest.raises(knmi_edr.KnmiProviderError, match="partial station catalogue"):
        knmi_edr.list_stations()
    assert len(calls) == 1


def test_location_id_is_quoted_and_window_is_bounded(opener: InstallOpener) -> None:
    calls = opener({"type": "CoverageCollection", "coverages": []})
    for hours in (0, knmi_edr.MAX_HOURS + 1):
        with pytest.raises(knmi_edr.KnmiConfigurationError, match="hours"):
            knmi_edr.fetch_observations(STATION, hours=hours)
    for station in (".", "..", "one,two", "one/two"):
        with pytest.raises(knmi_edr.KnmiConfigurationError, match="one valid"):
            knmi_edr.fetch_observations(station)
    assert calls == []
    result = knmi_edr.fetch_observations("STN:other ?")
    [(request, _)] = calls
    assert urlsplit(request.full_url).path.endswith("/STN%3Aother%20%3F")
    assert result.station.station_id == "STN:other ?"


@pytest.mark.parametrize(
    (
        "code",
        "standard_name",
        "unit",
        "method",
        "minutes",
        "variable",
        "canonical_unit",
        "expected_value",
    ),
    [
        (
            "rh",
            "relative_humidity",
            "%",
            "mean",
            1,
            WeatherVariable.RELATIVE_HUMIDITY,
            "%",
            2.5,
        ),
        (
            "td",
            "dew_point_temperature",
            "°C",
            "mean",
            1,
            WeatherVariable.DEW_POINT,
            "°C",
            2.5,
        ),
        (
            "p0",
            "air_pressure",
            "hPa",
            "mean",
            1,
            WeatherVariable.SURFACE_PRESSURE,
            "hPa",
            2.5,
        ),
        (
            "pp",
            "air_pressure_at_mean_sea_level",
            "hPa",
            "mean",
            1,
            WeatherVariable.PRESSURE_MSL,
            "hPa",
            2.5,
        ),
        (
            "qg",
            "surface_downwelling_shortwave_flux_in_air",
            "W/m^2",
            "mean",
            10,
            WeatherVariable.GLOBAL_IRRADIANCE,
            "W/m²",
            2.5,
        ),
        (
            "rg",
            "lwe_precipitation_rate",
            "mm/h",
            "mean",
            10,
            ObservationVariable.PRECIPITATION_INTENSITY,
            "mm/h",
            2.5,
        ),
        (
            "R1H",
            "lwe_thickness_of_precipitation_amount",
            "mm",
            "sum",
            60,
            WeatherVariable.PRECIPITATION,
            "mm",
            2.5,
        ),
        (
            "gff",
            "wind_speed_of_gust",
            "m/s",
            "maximum",
            10,
            WeatherVariable.WIND_GUST,
            "km/h",
            9.0,
        ),
    ],
    ids=["rh", "td", "p0", "pp", "qg", "rg", "R1H", "gff"],
)
def test_additional_variables_require_compatible_provider_metadata(
    coverage: dict[str, Any],
    opener: InstallOpener,
    code: str,
    standard_name: str,
    unit: str,
    method: str,
    minutes: int,
    variable: ObservedVariable,
    canonical_unit: str,
    expected_value: float,
) -> None:
    old_range = coverage["coverages"][0]["ranges"]["ta"]
    coverage["coverages"][0]["ranges"] = {code: old_range | {"values": [2.5, None]}}
    duration = "-PT1H" if code == "R1H" else f"-PT{minutes}M"
    coverage["parameters"] = {code: parameter(standard_name, unit, method, duration)}
    opener(coverage)
    result = knmi_edr.fetch_observations(STATION, parameters=(code,))
    observation = result.observations[0]
    expected_aggregation = {
        "mean": ObservationAggregation.MEAN,
        "maximum": ObservationAggregation.MAXIMUM,
        "sum": ObservationAggregation.SUM,
    }
    assert observation.variable is variable
    assert observation.unit == canonical_unit
    assert observation.value == pytest.approx(expected_value)
    assert observation.aggregation is expected_aggregation[method]
    assert observation.interval == MeasurementInterval(
        start=observation.valid_at - timedelta(minutes=minutes),
        end=observation.valid_at,
        duration=timedelta(minutes=minutes),
    )


@pytest.mark.parametrize("historical", [False, True])
def test_explicit_aligned_quality_flags_are_preserved_without_inventing_meanings(
    historical: bool, coverage: dict[str, Any], opener: InstallOpener
) -> None:
    coverage["parameters"]["ta_q"] = {
        "type": "Parameter",
        "observedProperty": {"id": "https://example.invalid/quality_flag"},
    }
    coverage["parameterGroups"] = [{"members": ["ta", "ta_q"]}]
    coverage["coverages"][0]["ranges"]["ta_q"] = {
        "type": "NdArray",
        "dataType": "integer",
        "axisNames": ["t"],
        "shape": [2],
        "values": [7, None],
    }
    opener(coverage)

    def fetch() -> knmi_edr.StationObservations:
        if historical:
            return knmi_edr.fetch_history(
                STATION, NOW - timedelta(hours=1), NOW, parameters=("ta", "ff")
            )
        return knmi_edr.fetch_observations(STATION, parameters=("ta", "ff"))

    result = fetch()
    first, wind, missing, _ = result.observations
    assert first.provider_quality_flags == (("ta_q", 7),)
    assert first.quality is ObservationQuality.UNKNOWN
    assert wind.provider_quality_flags == ()
    assert missing.provider_quality_flags == (("ta_q", None),)
    assert missing.quality is ObservationQuality.MISSING

    coverage["coverages"][0]["ranges"]["ta_q"]["values"].pop()
    opener(coverage)
    with pytest.raises(knmi_edr.KnmiProviderError, match="invalid"):
        fetch()


def test_unsorted_times_keep_their_values_and_own_axis_order(
    coverage: dict[str, Any], opener: InstallOpener
) -> None:
    item = coverage["coverages"][0]
    item["domain"]["axes"]["t"]["values"].reverse()
    item["ranges"]["ff"]["axisNames"] = ["x", "t", "y"]
    item["ranges"]["ff"]["shape"] = [1, 2, 1]
    opener(coverage)
    result = knmi_edr.fetch_observations(STATION, parameters=("ta", "ff"))
    assert [observation.value for observation in result.observations] == [
        None,
        18.0,
        0.0,
        7.2,
    ]


def test_cli_sanitizes_provider_control_characters_and_reflected_credentials(
    catalogue: dict[str, Any], opener: InstallOpener, capsys: pytest.CaptureFixture[str]
) -> None:
    catalogue["features"][0]["properties"]["name"] = f"{KEY}\nSecond line"
    opener(catalogue)
    assert weather_observations_cli.main(["--list-stations"]) == 0
    output = capsys.readouterr().out
    assert KEY not in output
    assert "[redacted]\\nSecond line" in output


@pytest.mark.parametrize(
    ("encoding", "label"), [("cp1252", r"\u0141ód\u017a"), ("utf-8", "Łódź")]
)
def test_cli_station_labels_respect_output_encoding(
    catalogue: dict[str, Any],
    opener: InstallOpener,
    monkeypatch: pytest.MonkeyPatch,
    encoding: str,
    label: str,
) -> None:
    catalogue["features"][0]["properties"]["name"] = f"Łódź {KEY}\x1b[2J"
    opener(catalogue)
    captured = io.BytesIO()
    with io.TextIOWrapper(captured, encoding=encoding, errors="strict") as output:
        with monkeypatch.context() as context:
            context.setattr(sys, "stdout", output)
            assert weather_observations_cli.main(["--list-stations"]) == 0
        output.flush()
        text = captured.getvalue().decode(encoding)
    assert rf"{label} [redacted]\x1b[2J" in text
    assert "\x1b" not in text
    assert KEY not in text


def test_cli_redacts_quality_flags_before_escaping_terminal_controls(
    coverage: dict[str, Any],
    opener: InstallOpener,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    key = "test'quote\"and\\backslash"
    coverage["parameters"]["ta_q"] = {
        "type": "Parameter",
        "observedProperty": {"id": "https://example.invalid/quality_flag"},
    }
    coverage["parameterGroups"] = [{"members": ["ta", "ta_q"]}]
    coverage["coverages"][0]["ranges"]["ta_q"] = {
        "type": "NdArray",
        "dataType": "string",
        "axisNames": ["t"],
        "shape": [2],
        "values": [f"{key}\x1b[2J\u202e", None],
    }
    opener(coverage)
    monkeypatch.setenv(knmi_edr.API_KEY_ENV, key)
    assert (
        weather_observations_cli.main(["--station", STATION, "--parameters", "ta,ff"])
        == 0
    )
    output = capsys.readouterr().out
    assert "ta_q=[redacted]\\x1b[2J\\u202e" in output
    assert "backslash" not in output
    assert "\x1b" not in output
    assert "\u202e" not in output
