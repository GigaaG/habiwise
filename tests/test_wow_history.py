"""Offline WOW monthly export tests with fictional station and row identities."""

import csv
import gzip
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from habiwise import observation_archive, wow_history
from habiwise.home import Coordinates
from habiwise.observation_archive import ObservationArchive, variable_id
from habiwise.observation_archive_cli import main
from habiwise.weather_observations import (
    ObservationAggregation,
    ObservationQuality,
    StationIdentity,
    WeatherStation,
)

SITE = "10000000-0000-4000-8000-000000000001"
ROW = "20000000-0000-4000-8000-000000000001"
FIELDS = (
    "extra",
    "humidity",
    "site_id",
    "dateutc",
    "id",
    "created_at",
    "updated_at",
    "tempf",
    "longitude",
    "altitude",
    "latitude",
    "dailyrainin",
)


def write_artifact(path: Path, rows: list[tuple[str, ...]]) -> None:
    with gzip.open(path, "wt", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(FIELDS)
        writer.writerows(rows)


def reading(
    identifier: str = ROW, temperature: str = "32", latitude: str = "51.5"
) -> tuple[str, ...]:
    return (
        'fictional, "é"\nsecond line',
        "-9.999e3",
        SITE,
        "2025-05-01 01:23:45",
        identifier,
        "2025-06-02 12:00:00",
        "2025-06-03 02:00:00",
        temperature,
        "5.2",
        "12",
        latitude,
        "0",
    )


def command(path: Path, database: Path, variables: str) -> list[str]:
    return [
        "--database",
        str(database),
        "import-wow",
        "--file",
        str(path),
        "--month",
        "2025-05",
        "--station",
        SITE,
        "--variables",
        variables,
    ]


def test_streaming_replay_and_coavailable_source_records(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path, database = tmp_path / "sample.csv.gz", tmp_path / "archive.sqlite3"
    other = "20000000-0000-4000-8000-000000000002"
    write_artifact(path, [reading(other, "50", "52.5"), reading(), reading()])
    args = command(
        path, database, "temperature,relative_humidity,cumulative_precipitation"
    )
    assert main(args) == 0
    assert not database.exists()
    initial = command(path, database, "temperature,relative_humidity")
    assert main([*initial, "--execute"]) == 0
    assert ObservationArchive(database).stats().observation_retrievals == 4
    assert main([*args, "--execute"]) == 0
    archive = ObservationArchive(database)
    rows = archive.query_observations(StationIdentity("WOW", SITE), history=True)
    assert len(rows) == archive.stats().observation_retrievals == 6
    assert (
        archive.query_observations(
            StationIdentity("WOW", SITE), as_of=datetime(2025, 6, 4, tzinfo=UTC)
        )
        == []
    )
    temperatures = [
        row for row in rows if row.observation.variable.name == "TEMPERATURE"
    ]
    assert [row.observation.value for row in temperatures] == [0, 10]
    first, second = [row.source_record for row in temperatures]
    assert first is not None and second is not None
    assert first.source_uuid == ROW and second.source_uuid == other
    assert first.latitude == 51.5 and second.latitude == 52.5
    assert first.received_at == datetime(2025, 6, 2, 12, tzinfo=UTC)
    assert temperatures[0].last_retrieved_at is None
    assert main([*args, "--execute"]) == 0
    assert main([*command(path, database, "temperature"), "--execute"]) == 0
    assert archive.stats().observation_retrievals == 6
    output = capsys.readouterr().out
    assert "Already processed" in output
    assert str(path) not in output and "second line" not in output


@pytest.mark.parametrize("corrupt_crc", [False, True])
def test_corrupt_gzip_tail_rolls_back(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    corrupt_crc: bool,
) -> None:
    path, database = tmp_path / "private.csv.gz", tmp_path / "archive.sqlite3"
    write_artifact(path, [reading()])
    damaged = bytearray(path.read_bytes())
    if corrupt_crc:
        damaged[-8] ^= 1
    else:
        del damaged[-3:]
    path.write_bytes(damaged)
    assert main([*command(path, database, "temperature"), "--execute"]) == 1
    assert "gzip" in capsys.readouterr().err
    assert ObservationArchive(database).stats().observation_retrievals == 0
    write_artifact(path, [reading()])
    assert main([*command(path, database, "temperature"), "--execute"]) == 0
    assert ObservationArchive(database).stats().observation_retrievals == 1


def test_units_irregular_times_and_unselected_station(tmp_path: Path) -> None:
    path, database = tmp_path / "sample.csv.gz", tmp_path / "archive.sqlite3"
    measured = {
        "tempf": "-40",
        "dewptf": "32",
        "humidity": "101",
        "baromin": "30",
        "absbaromin": "29",
        "windspeedmph": "10",
        "windgustmph": "20",
        "winddir": "0",
        "dailyrainin": "2",
        "solarradiation": "4e2",
    }
    first = (
        dict(zip(FIELDS, reading(), strict=True))
        | measured
        | {"altitude": "-9999", "latitude": "95"}
    )
    ignored = first | {
        "site_id": "10000000-0000-4000-8000-000000000002",
        "tempf": "invalid",
        "dateutc": "invalid",
    }
    second = first | {
        "id": "20000000-0000-4000-8000-000000000002",
        "dateutc": "2025-05-01 01:23:02",
        "latitude": "52",
    }
    with gzip.open(path, "wt", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(first))
        writer.writeheader()
        writer.writerows([first, ignored, second])
    assert main([*command(path, database, "rainin,visibility"), "--execute"]) == 2
    assert not database.exists()
    acquisition = "2026-07-14T16:30:00Z"
    assert (
        main(
            [
                *command(path, database, ",".join(wow_history.SUPPORTED_VARIABLES)),
                "--version-doi",
                "10.5281/zenodo.111111",
                "--acquired-at",
                acquisition,
                "--published-at",
                "2026-07-14T15:00:00Z",
                "--execute",
            ]
        )
        == 0
    )
    archive = ObservationArchive(database)
    rows = archive.query_observations(StationIdentity("WOW", SITE))
    assert len(rows) == 20
    assert {row.observation.valid_at.second for row in rows} == {2, 45}
    assert all(
        row.observation.interval is None
        and row.observation.quality is ObservationQuality.UNKNOWN
        for row in rows
    )
    by_name = {variable_id(row.observation.variable): row for row in rows[-10:]}
    assert {
        name: row.observation.value for name, row in by_name.items()
    } == pytest.approx(
        {
            "temperature": -40,
            "dew_point": 0,
            "relative_humidity": 101,
            "pressure_msl": 1015.9166,
            "surface_pressure": 982.0527,
            "wind_speed": 16.09344,
            "wind_gust": 32.18688,
            "wind_direction": 0,
            "cumulative_precipitation": 50.8,
            "solar_irradiance": 400,
        }
    )
    assert (
        by_name["wind_speed"].observation.aggregation is ObservationAggregation.INSTANT
    )
    assert (
        by_name["wind_gust"].observation.aggregation is ObservationAggregation.UNKNOWN
    )
    assert (
        by_name["cumulative_precipitation"].observation.aggregation
        is ObservationAggregation.CUMULATIVE
    )
    row = by_name["temperature"]
    assert (
        row.source_record is not None
        and row.source_record.latitude is None
        and row.source_record.altitude is None
    )
    assert row.source_record.longitude == 5.2
    assert row.last_retrieved_at == datetime.fromisoformat(acquisition)
    assert row.last_import is not None
    assert row.last_import.published_at == datetime(2026, 7, 14, 15, tzinfo=UTC)
    assert row.last_import.chunk.dataset_version == "10.5281/zenodo.111111"


def test_batches_rollback_and_source_correction_is_available_after_verification(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path, database = tmp_path / "sample.csv.gz", tmp_path / "archive.sqlite3"
    records = [
        reading(f"20000000-0000-4000-8000-{index:012d}") for index in range(1, 5)
    ]
    write_artifact(path, records)
    args = [*command(path, database, "temperature"), "--execute"]
    monkeypatch.setattr(wow_history, "BATCH_SIZE", 2)
    original = observation_archive._stage_artifact_receipt
    staged = 0

    def interrupt(*args: object) -> bool:
        nonlocal staged
        staged += 1
        if staged == 3:
            raise KeyboardInterrupt
        return original(*args)  # type: ignore[arg-type]

    with monkeypatch.context() as patch:
        patch.setattr(observation_archive, "_stage_artifact_receipt", interrupt)
        assert main(args) == 130
    archive = ObservationArchive(database)
    assert staged == 3 and archive.stats().observation_retrievals == 0
    with sqlite3.connect(database) as db:
        for table in ("historical_imports", "historical_source_records"):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    assert main(args) == 0
    station = StationIdentity("WOW", SITE)
    rows = archive.query_observations(station)
    cutoff = rows[0].last_available_at
    replacement = reading(temperature="68", latitude="52")
    write_artifact(path, [replacement])
    previous = rows[0].observation
    live = replace(previous, retrieved_at=cutoff - timedelta(seconds=1))
    archive.ingest(
        [WeatherStation(station, "Fictional", Coordinates(51.5, 5.2))],
        [live],
        station_retrieved_at=live.retrieved_at,
    )
    assert main(args) == 0
    before = archive.query_observations(
        station, as_of=cutoff, history=True, limit=1, offset=1
    )
    assert len(before) == 1 and before[0].observation.value == 0
    after = archive.query_observations(station, history=True, limit=2, offset=1)
    assert [row.observation.value for row in after] == [0, 20]
    assert after[-1].last_available_at > cutoff
    assert (
        after[-1].source_record is not None and after[-1].source_record.latitude == 52
    )
    with sqlite3.connect(database) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize(
    "format_error", ["utf8", "malformed_csv", "field_limit", "row_limit"]
)
def test_parse_errors_and_bounded_inspection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    format_error: str,
) -> None:
    path, database = tmp_path / "private-artifact.csv.gz", tmp_path / "archive.sqlite3"
    write_artifact(path, [reading()])
    start = gzip.decompress(path.read_bytes())
    appended = {
        "utf8": b"\xff",
        "malformed_csv": b'not"valid,another',
        "field_limit": b"x" * (wow_history._MAX_FIELD_CHARS + 1),
        "row_limit": b"x" * 1024,
    }[format_error]
    if format_error == "row_limit":
        monkeypatch.setattr(wow_history, "_MAX_ROW_BYTES", 512)
    path.write_bytes(gzip.compress(start + appended))
    assert main(["inspect-wow", "--file", str(path), "--sample-rows", "1"]) == 0
    assert SITE in capsys.readouterr().out
    assert main([*command(path, database, "temperature"), "--execute"]) == 1
    assert str(path) not in capsys.readouterr().err
    assert ObservationArchive(database).stats().observation_retrievals == 0


def test_conflicting_repeat_of_one_uuid_rejects_artifact(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path, database = tmp_path / "sample.csv.gz", tmp_path / "archive.sqlite3"
    write_artifact(path, [reading(), reading(temperature="34")])
    assert main([*command(path, database, "temperature"), "--execute"]) == 1
    diagnostic = capsys.readouterr().err
    assert "Conflicting historical content" in diagnostic and ROW not in diagnostic
    assert ObservationArchive(database).stats().observations == 0
