"""Offline inspection and explicitly selected provider ingestion."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from habiwise import knmi_edr, observation_archive_cli, wow
from habiwise.home import Coordinates
from habiwise.observation_archive import ObservationArchive
from habiwise.weather import WeatherVariable
from habiwise.weather_observations import (
    StationIdentity,
    WeatherObservation,
    WeatherStation,
)

NOW = datetime(2025, 1, 2, 13, tzinfo=UTC)
STATION = WeatherStation(
    StationIdentity("KNMI", "fictional"),
    "Fictional station",
    Coordinates(51.5, 5.2),
)


def test_cli_inspects_offline_and_suppresses_private_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(knmi_edr.API_KEY_ENV, "fictional-secret")
    knmi_request = Mock(side_effect=AssertionError("unexpected KNMI access"))
    wow_request = Mock(side_effect=AssertionError("unexpected WOW access"))
    monkeypatch.setattr(knmi_edr, "_request", knmi_request)
    monkeypatch.setattr(wow, "_request", wow_request)
    path = tmp_path / "private-directory" / "weather.sqlite3"
    args = ["--database", str(path)]
    assert observation_archive_cli.main([*args, "stats"]) == 1
    assert not path.parent.exists()
    assert observation_archive_cli.main([*args, "init"]) == 0
    archive = ObservationArchive(path)
    station = replace(STATION, display_name="Example\x1b[0m fictional-secret")
    observation = WeatherObservation(
        station.identity,
        WeatherVariable.TEMPERATURE,
        0,
        NOW,
        NOW,
        provider_quality_flags=(("raw-flag", "fictional-secret"),),
    )
    archive.ingest([station], [observation], station_retrieved_at=NOW)
    assert observation_archive_cli.main([*args, "stats"]) == 0
    assert observation_archive_cli.main([*args, "stations"]) == 0
    query = [
        *args,
        "query",
        "--provider",
        "KNMI",
        "--station",
        "fictional",
        "--start",
        "2025-01-02T13:00:00Z",
        "--end",
        "2025-01-02T13:01:00Z",
        "--variable",
        "temperature",
    ]
    assert (
        observation_archive_cli.main([*query, "--as-of", "2025-01-02T12:59:59Z"]) == 0
    )
    assert observation_archive_cli.main(query) == 0
    captured = capsys.readouterr()
    assert "temperature 0 " in captured.out
    assert captured.out.count("temperature 0 ") == 1
    assert "[redacted]" in captured.out
    assert "\\x1b" in captured.out
    for private in (
        "private-directory",
        "fictional-secret",
        "\x1b",
        "raw-flag",
        "51.5",
    ):
        assert private not in captured.out + captured.err
    knmi_request.assert_not_called()
    wow_request.assert_not_called()


def test_stats_lightweight_reports_the_omitted_revision_count(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "weather.sqlite3"
    ObservationArchive(path).initialize()
    args = ["--database", str(path), "stats"]
    assert observation_archive_cli.main(args) == 0
    full = capsys.readouterr().out
    assert full == (
        "Schema version  1\n"
        "Stations  0\n"
        "Station metadata versions  0\n"
        "Station retrievals  0\n"
        "Observations  0\n"
        "Observation revisions  0\n"
        "Observation retrievals  0\n"
    )
    assert observation_archive_cli.main([*args, "--lightweight"]) == 0
    lightweight = capsys.readouterr().out
    assert lightweight == full.replace("Observation revisions  0\n", "") + (
        "Observation revisions  omitted (--lightweight)\n"
    )


@pytest.mark.parametrize(
    ("option", "offset"),
    [
        ("--start", "+00:60"),
        ("--end", "-01:60"),
        ("--as-of", "+0060"),
        ("--as-of", "+00:00:60"),
    ],
)
def test_query_rejects_malformed_offsets(
    option: str, offset: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    timestamps = {
        "--start": "2025-01-02T13:00:00Z",
        "--end": "2025-01-02T14:00:00Z",
        "--as-of": "2025-01-02T14:00:00Z",
    }
    timestamps[option] = f"2025-01-02T13:30:00{offset}"
    command = [
        "--database",
        str(tmp_path / "weather.sqlite3"),
        "query",
        "--provider",
        "KNMI",
        "--station",
        "fictional",
    ]
    for name, value in timestamps.items():
        command.extend((name, value))
    with pytest.raises(SystemExit) as error:
        observation_archive_cli.main(command)
    assert error.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"Invalid timestamp for {option}." in captured.err
    assert "ISO 8601 timestamp with a valid UTC offset" in captured.err
    assert timestamps[option] not in captured.err


def test_query_normalizes_offsets_and_keeps_microsecond_boundaries(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "weather.sqlite3"
    archive = ObservationArchive(path)
    archive.initialize()
    valid_at = NOW.replace(microsecond=123456)
    first = WeatherObservation(
        STATION.identity,
        WeatherVariable.TEMPERATURE,
        42,
        valid_at,
        valid_at + timedelta(minutes=10),
    )
    later_revision = replace(
        first,
        value=43,
        retrieved_at=first.retrieved_at + timedelta(microseconds=1),
    )
    next_measurement = replace(
        first,
        value=44,
        valid_at=valid_at + timedelta(microseconds=1),
    )
    archive.ingest(
        [STATION],
        [first, later_revision, next_measurement],
        station_retrieved_at=NOW,
    )
    assert (
        observation_archive_cli.main(
            [
                "--database",
                str(path),
                "query",
                "--provider",
                "KNMI",
                "--station",
                "fictional",
                "--start",
                "2025-01-02T14:30:00.123456+01:30",
                "--end",
                "2025-01-02T11:00:00.123457-02:00",
                "--as-of",
                "20250102T141000.123456+0100",
            ]
        )
        == 0
    )
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("2025-01-02T13:00:00.123456Z  temperature 42 ")
    assert "last 2025-01-02T13:10:00.123456Z" in lines[0]


def test_knmi_ingestion_only_requests_one_station_and_bounded_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = replace(STATION, identity=StationIdentity("KNMI", "elsewhere"))
    observation = WeatherObservation(
        STATION.identity,
        WeatherVariable.TEMPERATURE,
        0,
        NOW,
        NOW + timedelta(seconds=1),
    )
    catalogue = Mock(return_value=knmi_edr.StationCatalogue(NOW, (other, STATION)))
    fetch = Mock(
        return_value=knmi_edr.StationObservations(
            STATION.identity, None, observation.retrieved_at, (observation,), ()
        )
    )
    monkeypatch.setattr(knmi_edr, "fetch_station_catalogue", catalogue)
    monkeypatch.setattr(knmi_edr, "fetch_observations", fetch)
    path = tmp_path / "weather.sqlite3"
    command = ["--database", str(path), "ingest-knmi", "--station", "fictional"]
    assert observation_archive_cli.main([*command, "--hours", "25"]) == 2
    catalogue.assert_not_called()
    fetch.assert_not_called()

    assert (
        observation_archive_cli.main(
            [*command, "--hours", "2", "--parameters", "ta,ff"]
        )
        == 0
    )
    catalogue.assert_called_once_with()
    fetch.assert_called_once_with("fictional", hours=2, parameters=("ta", "ff"))
    archive = ObservationArchive(path)
    assert archive.list_stations() == [STATION]
    row = archive.query_observations(STATION.identity)[0]
    assert row.observation == observation
    assert row.station_metadata is not None
    assert row.station_metadata.retrieved_at == NOW


def test_wow_ingestion_uses_one_snapshot_and_archives_only_selected_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second, omitted = (
        replace(STATION, identity=StationIdentity("WOW", name))
        for name in ("first", "second", "omitted")
    )
    observations = tuple(
        WeatherObservation(
            station.identity, WeatherVariable.TEMPERATURE, value, NOW, NOW
        )
        for value, station in enumerate((first, second, omitted))
    )
    fetch = Mock(
        return_value=wow.WowSnapshot(
            NOW, (first, second, omitted), observations, 3, 0, 0, 0, 0, 0, 0
        )
    )
    monkeypatch.setattr(wow, "fetch_snapshot", fetch)
    path = tmp_path / "weather.sqlite3"
    command = [
        "--database",
        str(path),
        "ingest-wow",
        "--station",
        "first",
        "--station",
        "second",
        "--station",
        "first",
    ]
    assert observation_archive_cli.main([*command, "--station", "absent"]) == 1
    fetch.assert_called_once_with()
    archive = ObservationArchive(path)
    assert archive.stats().stations == 0
    fetch.reset_mock()

    assert observation_archive_cli.main(command) == 0
    fetch.assert_called_once_with()
    assert archive.list_stations() == [first, second]
    assert archive.stats().observations == 2
    assert archive.query_observations(omitted.identity) == []


@pytest.mark.parametrize("provider", ["knmi", "wow"])
def test_ingestion_errors_do_not_echo_provider_details(
    provider: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    secret = "raw response and private details"
    if provider == "knmi":
        monkeypatch.setattr(
            knmi_edr,
            "fetch_station_catalogue",
            Mock(side_effect=knmi_edr.KnmiProviderError(secret)),
        )
    else:
        monkeypatch.setattr(
            wow, "fetch_snapshot", Mock(side_effect=wow.WowProviderError(secret))
        )
    path = tmp_path / "private-path" / "weather.sqlite3"
    assert (
        observation_archive_cli.main(
            [
                "--database",
                str(path),
                f"ingest-{provider}",
                "--station",
                "fictional",
            ]
        )
        == 1
    )
    captured = capsys.readouterr()
    assert provider.upper() in captured.err
    assert secret not in captured.err
    assert "private-path" not in captured.err
    assert ObservationArchive(path).stats().stations == 0
