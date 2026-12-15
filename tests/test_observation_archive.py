"""Offline behavior of the local observation archive."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from habiwise import observation_archive
from habiwise.home import Coordinates
from habiwise.observation_archive import (
    ArchivedObservation,
    ArchivedStationMetadata,
    ArchiveError,
    HistoricalChunk,
    ObservationArchive,
)
from habiwise.weather import WeatherVariable
from habiwise.weather_observations import (
    MeasurementInterval,
    MetadataOrigin,
    ObservationAggregation,
    ObservationQuality,
    ObservationVariable,
    StationClassification,
    StationIdentity,
    StationMetadata,
    WeatherObservation,
    WeatherStation,
)

VALID = datetime(2025, 1, 2, 12, 0, 0, 123456, UTC)
FIRST = VALID + timedelta(hours=1)
LATER = FIRST + timedelta(minutes=5)
LAST = LATER + timedelta(minutes=5)
STATION = WeatherStation(
    StationIdentity("fictional", " 001/a "),
    "Fictional ridge",
    Coordinates(51.5, 5.2),
    StationClassification.COMMUNITY,
    elevation_m=StationMetadata(MetadataOrigin.REPORTED, 2.5),
    country_code=StationMetadata(MetadataOrigin.INFERRED, "NL"),
    region=StationMetadata(MetadataOrigin.ABSENT),
    supported_variables=StationMetadata(
        MetadataOrigin.REPORTED,
        frozenset({WeatherVariable.TEMPERATURE, ObservationVariable.SOLAR_IRRADIANCE}),
    ),
    reporting_interval=StationMetadata(
        MetadataOrigin.REPORTED, timedelta(minutes=10, microseconds=3)
    ),
)
READING = WeatherObservation(
    STATION.identity, WeatherVariable.TEMPERATURE, 0, VALID, FIRST
)


@pytest.fixture
def archive(tmp_path: Path) -> ObservationArchive:
    archive = ObservationArchive(tmp_path / "nested" / "weather.sqlite3")
    archive.initialize()
    return archive


def test_initialize_reopen_and_reject_newer_schema(
    archive: ObservationArchive,
) -> None:
    archive.ingest([STATION], [READING], station_retrieved_at=FIRST)
    reopened = ObservationArchive(archive.path)
    reopened.initialize()
    assert reopened.stats().schema_version == 1
    assert reopened.list_stations() == [STATION]
    with sqlite3.connect(archive.path) as connection:
        connection.execute("PRAGMA user_version = 2")
    with pytest.raises(ArchiveError, match="newer"):
        reopened.initialize()
    with pytest.raises(ArchiveError, match="newer"):
        reopened.stats()
    with sqlite3.connect(archive.path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (2,)
        assert connection.execute("SELECT COUNT(*) FROM stations").fetchone() == (1,)


def test_lightweight_stats_match_full_counts_without_reading_revision_content(
    archive: ObservationArchive, monkeypatch: pytest.MonkeyPatch
) -> None:
    def check_counts() -> None:
        full = archive.stats()
        with monkeypatch.context() as patch:
            connect = archive._connect

            def authorize(
                action: int,
                table: str | None,
                column: str | None,
                database: str | None,
                source: str | None,
            ) -> int:
                if (
                    action == sqlite3.SQLITE_READ
                    and table == "observation_retrievals"
                    and column == "content_id"
                ):
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            @contextmanager
            def guarded_connect() -> Iterator[sqlite3.Connection]:
                with connect() as db:
                    db.set_authorizer(authorize)
                    yield db

            patch.setattr(archive, "_connect", guarded_connect)
            with pytest.raises(ArchiveError):
                archive.stats()
            counts = archive.lightweight_stats()

        expected = asdict(full)
        del expected["observation_revisions"]
        assert asdict(counts) == expected

    check_counts()
    restored = replace(READING, retrieved_at=LAST)
    revised = replace(READING, value=1, retrieved_at=LATER)
    archive.ingest([STATION], [restored, READING, READING], station_retrieved_at=FIRST)
    archive.ingest([], [revised, revised])
    full = archive.stats()
    assert (
        full.observations,
        full.observation_revisions,
        full.observation_retrievals,
    ) == (1, 3, 3)
    check_counts()


def test_full_domain_round_trip(archive: ObservationArchive) -> None:
    offset = timezone(timedelta(hours=2))
    duration = timedelta(minutes=1, microseconds=7)
    reading = replace(
        READING,
        value=2**100,
        valid_at=VALID.astimezone(offset),
        retrieved_at=FIRST.astimezone(offset),
        interval=MeasurementInterval(VALID - duration, VALID, duration),
        aggregation=ObservationAggregation.MEAN,
        quality=ObservationQuality.VERIFIED,
        provider_quality_flags=(
            ("flag", True),
            ("flag", 1),
            ("other", 1.0),
            ("flag", "1"),
            ("unknown", None),
        ),
    )
    missing = replace(
        reading,
        valid_at=VALID + timedelta(microseconds=1),
        value=None,
        quality=ObservationQuality.UNKNOWN,
        interval=None,
    )
    archive.ingest([STATION], [missing, reading], station_retrieved_at=FIRST)
    rows = archive.query_observations(STATION.identity)
    assert archive.list_stations() == [STATION]
    assert [row.observation for row in rows] == [reading, missing]
    actual = rows[0].observation
    assert actual.valid_at.tzinfo is UTC
    assert actual.unit == "°C"
    assert tuple(type(flag) for _, flag in actual.provider_quality_flags) == (
        bool,
        int,
        float,
        str,
        type(None),
    )
    assert rows[0].station_metadata is not None
    assert rows[0].station_metadata.station == STATION
    assert rows[0].station_metadata.retrieved_at == FIRST


def test_history_reconstructs_a_b_a_after_out_of_order_ingestion(
    archive: ObservationArchive,
) -> None:
    second_a = replace(READING, retrieved_at=LAST)
    middle_b = replace(READING, value=1, retrieved_at=LATER)
    first = archive.ingest([STATION], [second_a], station_retrieved_at=FIRST)
    assert (
        first.stations_inserted,
        first.observations_inserted,
        first.revisions_added,
    ) == (1, 1, 1)
    early = archive.ingest([], [READING, READING])
    assert (
        early.revisions_added,
        early.unchanged_observations,
        early.retrievals_added,
    ) == (0, 2, 1)
    run = archive.query_observations(STATION.identity)[0]
    assert (run.first_retrieved_at, run.last_retrieved_at) == (FIRST, LAST)
    split = archive.ingest([], [middle_b])
    assert (split.revisions_added, split.unchanged_observations) == (2, 0)
    history = archive.query_observations(STATION.identity, history=True)
    assert [row.observation for row in history] == [READING, middle_b, second_a]
    assert [row.first_retrieved_at for row in history] == [FIRST, LATER, LAST]
    assert archive.query_observations(STATION.identity, as_of=VALID) == []
    assert archive.query_observations(STATION.identity, as_of=LATER)[0] == history[1]
    assert archive.query_observations(STATION.identity, as_of=FIRST)[0] == history[0]
    assert archive.query_observations(STATION.identity)[0] == history[2]
    assert archive.stats().observation_retrievals == 3


def test_metadata_snapshots_are_deduplicated_and_pinned_to_retrievals(
    archive: ObservationArchive,
) -> None:
    relocated = replace(
        STATION,
        coordinates=Coordinates(52, 5),
        classification=StationClassification.OFFICIAL,
        supported_variables=StationMetadata(MetadataOrigin.REPORTED, frozenset()),
        reporting_interval=StationMetadata(MetadataOrigin.ABSENT),
    )
    interim = replace(STATION, coordinates=Coordinates(51.8, 5.2))
    empty = archive.ingest([STATION], [READING], station_retrieved_at=FIRST)
    assert empty.station_metadata_versions_added == 1
    updated = archive.ingest(
        [relocated], [replace(READING, retrieved_at=LAST)], station_retrieved_at=LAST
    )
    assert (updated.stations_updated, updated.station_metadata_versions_added) == (1, 1)
    assert updated.revisions_added == 0
    historical = archive.ingest([interim], [], station_retrieved_at=LATER)
    assert (
        historical.stations_updated,
        historical.station_metadata_versions_added,
    ) == (0, 1)
    unchanged = archive.ingest(
        [relocated], [], station_retrieved_at=LAST + timedelta(seconds=1)
    )
    assert (unchanged.stations_updated, unchanged.station_metadata_versions_added) == (
        0,
        0,
    )
    assert archive.list_stations() == [relocated]
    assert [row.station for row in archive.station_history(STATION.identity)] == [
        STATION,
        interim,
        relocated,
        relocated,
    ]
    first = archive.query_observations(STATION.identity, as_of=LATER)[0]
    latest = archive.query_observations(STATION.identity)[0]
    assert first.observation == READING
    assert first.station_metadata is not None
    assert first.station_metadata.station == STATION
    assert latest.first_retrieved_at == FIRST
    assert latest.station_metadata is not None
    assert latest.station_metadata.station == relocated
    assert latest.station_metadata.retrieved_at == LAST
    assert archive.stats().station_metadata_versions == 3

    archive.ingest([STATION], [], station_retrieved_at=LAST + timedelta(seconds=2))
    assert archive.list_stations() == [STATION]
    assert archive.stats().station_metadata_versions == 3


def test_observation_retrieved_before_known_metadata_keeps_unknown_context(
    archive: ObservationArchive,
) -> None:
    archive.ingest([STATION], [READING], station_retrieved_at=LATER)
    assert archive.query_observations(STATION.identity)[0].station_metadata is None
    archive.ingest([STATION], [READING], station_retrieved_at=FIRST)
    assert archive.query_observations(STATION.identity)[0].station_metadata is None
    assert archive.stats().station_retrievals == 2
    assert archive.stats().observation_retrievals == 1


def test_provider_identity_range_order_and_pagination(
    archive: ObservationArchive,
) -> None:
    other = replace(
        STATION, identity=StationIdentity("another", STATION.identity.station_id)
    )
    relative = replace(
        READING,
        variable=WeatherVariable.RELATIVE_HUMIDITY,
        value=90.0,
    )
    at_end = replace(READING, valid_at=VALID + timedelta(microseconds=1), value=5)
    prior = replace(READING, valid_at=VALID - timedelta(microseconds=1), value=-1)
    foreign = replace(READING, station=other.identity, value=12)
    archive.ingest(
        [STATION, other],
        [at_end, READING, relative, prior, foreign],
        station_retrieved_at=FIRST,
    )
    assert archive.list_stations(limit=1) == [other]
    assert archive.list_stations(offset=1) == [STATION]
    assert [
        row.observation
        for row in archive.query_observations(
            STATION.identity, start=VALID, end=at_end.valid_at
        )
    ] == [relative, READING]
    assert (
        archive.query_observations(
            STATION.identity, start=VALID, end=at_end.valid_at, limit=1, offset=1
        )[0].observation
        == READING
    )
    assert (
        archive.query_observations(
            STATION.identity,
            variable=WeatherVariable.TEMPERATURE,
            start=VALID,
            end=at_end.valid_at,
        )[0].observation
        == READING
    )
    assert archive.query_observations(other.identity)[0].observation == foreign
    for limit in (0, 1001):
        with pytest.raises(ArchiveError, match="page size"):
            archive.list_stations(limit=limit)
    with pytest.raises(ArchiveError, match="range"):
        archive.query_observations(STATION.identity, start=VALID, end=VALID)
    with pytest.raises(ArchiveError, match="timezone-aware"):
        archive.query_observations(STATION.identity, as_of=FIRST.replace(tzinfo=None))


@pytest.mark.parametrize("history", [False, True])
def test_pages_preserve_revision_boundaries_and_historical_eligibility(
    archive: ObservationArchive, history: bool
) -> None:
    repeated = replace(READING, retrieved_at=FIRST + timedelta(minutes=1))
    changed = replace(
        READING,
        retrieved_at=LATER,
        quality=ObservationQuality.PROVISIONAL,
        provider_quality_flags=(("flag", True),),
    )
    restored = replace(READING, retrieved_at=LAST)
    missing = replace(
        restored,
        variable=WeatherVariable.RELATIVE_HUMIDITY,
        value=None,
        quality=ObservationQuality.MISSING,
    )
    short = replace(
        READING, interval=MeasurementInterval(duration=timedelta(minutes=1))
    )
    long = replace(READING, interval=MeasurementInterval(duration=timedelta(minutes=5)))
    instant = replace(READING, aggregation=ObservationAggregation.INSTANT)
    updated = replace(STATION, display_name="Later fictional snapshot")
    backfilled = replace(STATION, display_name="Backfilled fictional snapshot")
    other = replace(
        STATION, identity=StationIdentity("another", STATION.identity.station_id)
    )
    end = VALID + timedelta(minutes=1)
    archive.ingest(
        [STATION, other],
        [
            READING,
            repeated,
            short,
            long,
            instant,
            replace(READING, valid_at=end),
            replace(READING, valid_at=VALID - timedelta(minutes=1)),
            replace(READING, station=other.identity),
        ],
        station_retrieved_at=FIRST,
    )
    archive.ingest([updated], [restored, missing], station_retrieved_at=LAST)
    archive.ingest([], [changed])
    archive.ingest([backfilled], [changed, restored], station_retrieved_at=LATER)

    initial = ArchivedStationMetadata(STATION, FIRST)
    final = ArchivedStationMetadata(updated, LAST)
    tied = [
        ArchivedObservation(item, FIRST, initial) for item in (instant, long, short)
    ]
    first_a = ArchivedObservation(READING, FIRST, initial)
    extended_a = ArchivedObservation(repeated, FIRST, initial)
    run_b = ArchivedObservation(changed, LATER, initial)
    last_a = ArchivedObservation(restored, LAST, final)
    missing_row = ArchivedObservation(missing, LAST, final)
    for cutoff, expected in (
        (FIRST - timedelta(microseconds=1), []),
        (FIRST, [*tied, first_a]),
        (FIRST + timedelta(minutes=2), [*tied, extended_a]),
        (LATER, [*tied, extended_a, run_b] if history else [*tied, run_b]),
        (
            LAST - timedelta(microseconds=1),
            [*tied, extended_a, run_b] if history else [*tied, run_b],
        ),
        (
            LAST,
            [missing_row, *tied, extended_a, run_b, last_a]
            if history
            else [missing_row, *tied, last_a],
        ),
        (
            None,
            [missing_row, *tied, extended_a, run_b, last_a]
            if history
            else [missing_row, *tied, last_a],
        ),
    ):
        for variable in (None, WeatherVariable.TEMPERATURE):
            matching = [
                row
                for row in expected
                if variable is None or row.observation.variable is variable
            ]
            for offset in range(len(matching) + 2):
                assert (
                    archive.query_observations(
                        STATION.identity,
                        variable=variable,
                        start=VALID,
                        end=end,
                        history=history,
                        as_of=cutoff,
                        limit=2,
                        offset=offset,
                    )
                    == matching[offset : offset + 2]
                )

    assert (
        archive.query_observations(
            STATION.identity, start=end + timedelta(minutes=1), history=history, limit=1
        )
        == []
    )


def test_measurement_semantics_are_distinct_logical_observations(
    archive: ObservationArchive,
) -> None:
    readings = [
        READING,
        replace(READING, aggregation=ObservationAggregation.INSTANT),
        replace(READING, interval=MeasurementInterval(start=VALID)),
        replace(READING, interval=MeasurementInterval(end=VALID)),
        replace(READING, interval=MeasurementInterval(duration=timedelta(minutes=1))),
        replace(READING, interval=MeasurementInterval(duration=timedelta(minutes=5))),
        replace(
            READING,
            variable=WeatherVariable.PRECIPITATION,
            aggregation=ObservationAggregation.SUM,
        ),
        replace(
            READING,
            variable=ObservationVariable.PRECIPITATION_INTENSITY,
            aggregation=ObservationAggregation.RATE,
        ),
        replace(
            READING,
            variable=ObservationVariable.CUMULATIVE_PRECIPITATION,
            aggregation=ObservationAggregation.CUMULATIVE,
        ),
        replace(READING, variable=ObservationVariable.SOLAR_IRRADIANCE),
        replace(READING, variable=WeatherVariable.GLOBAL_IRRADIANCE),
    ]
    counts = archive.ingest([STATION], readings, station_retrieved_at=FIRST)
    assert counts.observations_inserted == counts.revisions_added == len(readings)
    assert {
        row.observation for row in archive.query_observations(STATION.identity)
    } == set(readings)


def test_quality_changes_form_revisions_even_with_the_same_value(
    archive: ObservationArchive,
) -> None:
    first = replace(READING, provider_quality_flags=(("flag", True),))
    same_number_new_type = replace(
        first,
        provider_quality_flags=(("flag", 1),),
        retrieved_at=LATER,
    )
    verified = replace(
        same_number_new_type,
        quality=ObservationQuality.VERIFIED,
        retrieved_at=LAST,
    )
    archive.ingest(
        [STATION], [verified, first, same_number_new_type], station_retrieved_at=FIRST
    )
    history = archive.query_observations(STATION.identity, history=True)
    assert [row.observation.quality for row in history] == [
        ObservationQuality.UNKNOWN,
        ObservationQuality.UNKNOWN,
        ObservationQuality.VERIFIED,
    ]
    assert [type(row.observation.provider_quality_flags[0][1]) for row in history] == [
        bool,
        int,
        int,
    ]


def test_as_of_clips_an_unchanged_run_to_its_last_eligible_retrieval(
    archive: ObservationArchive,
) -> None:
    repeated = replace(READING, retrieved_at=LATER)
    archive.ingest([STATION], [READING, repeated], station_retrieved_at=FIRST)
    (first,) = archive.query_observations(STATION.identity, as_of=FIRST)
    (last,) = archive.query_observations(STATION.identity, history=True)
    assert (first.first_retrieved_at, first.last_retrieved_at) == (FIRST, FIRST)
    assert (last.first_retrieved_at, last.last_retrieved_at) == (FIRST, LATER)
    assert first.observation == READING
    assert last.observation == repeated


def test_conflicting_retrievals_reject_entire_batch(
    archive: ObservationArchive,
) -> None:
    archive.ingest([STATION], [READING], station_retrieved_at=FIRST)
    other = replace(STATION, identity=StationIdentity("fictional", "elsewhere"))
    changed = replace(STATION, display_name="different")
    with pytest.raises(ArchiveError, match="Conflicting station metadata"):
        archive.ingest([other, changed], [], station_retrieved_at=FIRST)
    with pytest.raises(ArchiveError, match="Conflicting observation content"):
        archive.ingest(
            [other], [replace(READING, value=99)], station_retrieved_at=FIRST
        )
    with pytest.raises(ArchiveError, match="unknown station"):
        earlier = replace(READING, valid_at=VALID - timedelta(minutes=10))
        unknown = replace(READING, station=StationIdentity("fictional", "unknown"))
        archive.ingest([other], [earlier, unknown], station_retrieved_at=FIRST)
    assert archive.list_stations() == [STATION]
    assert archive.stats().station_metadata_versions == 1
    assert archive.stats().observation_retrievals == 1
    assert archive.query_observations(STATION.identity)[0].observation == READING


def test_batch_rolls_back_on_interruption(archive: ObservationArchive) -> None:
    def interrupted() -> Iterator[WeatherObservation]:
        yield READING
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        archive.ingest([STATION], interrupted(), station_retrieved_at=FIRST)
    summary = archive.stats()
    assert (
        summary.stations == summary.observations == summary.observation_retrievals == 0
    )
    assert (
        archive.ingest(
            [STATION], [READING], station_retrieved_at=FIRST
        ).retrievals_added
        == 1
    )


def test_archive_write_connections_enforce_foreign_keys(
    archive: ObservationArchive,
) -> None:
    with sqlite3.connect(archive.path) as connection:
        connection.execute("""
            CREATE TRIGGER invalid_metadata BEFORE INSERT ON station_retrievals
            BEGIN
                INSERT INTO station_retrievals(station_key, retrieved_at, metadata_id)
                VALUES (NEW.station_key + 100, NEW.retrieved_at, NEW.metadata_id);
            END
            """)
    with pytest.raises(ArchiveError, match="constraints rejected"):
        archive.ingest([STATION], [READING], station_retrieved_at=FIRST)
    stats = archive.stats()
    assert stats.stations == stats.station_metadata_versions == stats.observations == 0


def test_failed_schema_creation_is_transactional(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = ObservationArchive(tmp_path / "weather.sqlite3")
    schema = observation_archive._SCHEMA
    monkeypatch.setattr(observation_archive, "_SCHEMA", (*schema, schema[0]))
    with pytest.raises(ArchiveError, match="access failed"):
        archive.initialize()
    with sqlite3.connect(archive.path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (0,)
        assert connection.execute("SELECT COUNT(*) FROM sqlite_schema").fetchone() == (
            0,
        )
    monkeypatch.setattr(observation_archive, "_SCHEMA", schema)
    archive.initialize()
    assert archive.stats().schema_version == 1


def test_invalid_or_unrelated_files_are_left_intact(tmp_path: Path) -> None:
    path = tmp_path / "private-directory" / "weather.sqlite3"
    path.parent.mkdir()
    path.write_bytes(b"private-invalid-content")
    archive = ObservationArchive(path)
    with pytest.raises(ArchiveError, match="invalid or damaged") as error:
        archive.initialize()
    assert "private" not in str(error.value)
    assert path.read_bytes() == b"private-invalid-content"

    other = path.with_name("unrelated.db")
    with sqlite3.connect(other) as connection:
        connection.execute("CREATE TABLE sample (value TEXT)")
        connection.execute("INSERT INTO sample VALUES ('keep')")
    with pytest.raises(ArchiveError, match="Unsupported"):
        ObservationArchive(other).initialize()
    with sqlite3.connect(other) as connection:
        assert connection.execute("SELECT value FROM sample").fetchall() == [("keep",)]
    with pytest.raises(ArchiveError, match="permissions"):
        ObservationArchive(path.parent).initialize()


def test_earlier_development_v1_is_rejected_without_writing(tmp_path: Path) -> None:
    path = tmp_path / "private-earlier-archive.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute(f"PRAGMA application_id = {observation_archive._APPLICATION_ID}")
        db.execute("PRAGMA user_version = 1")
        for definition in observation_archive._SCHEMA[:5]:
            db.execute(definition)
        db.execute("""
            CREATE TABLE observation_retrievals (
                observation_id INTEGER NOT NULL,
                retrieved_at TEXT NOT NULL,
                station_key INTEGER NOT NULL,
                content_id INTEGER NOT NULL REFERENCES observation_content(id),
                station_retrieved_at TEXT,
                PRIMARY KEY (observation_id, retrieved_at),
                FOREIGN KEY (station_key, observation_id) REFERENCES observations(station_key, id),
                FOREIGN KEY (station_key, station_retrieved_at)
                    REFERENCES station_retrievals(station_key, retrieved_at),
                CHECK (station_retrieved_at <= retrieved_at)
            ) WITHOUT ROWID
        """)
        db.execute(
            "INSERT INTO stations(provider, station_id) VALUES ('fictional', 'preserve-me')"
        )
    original = path.read_bytes()
    for action in (ObservationArchive(path).initialize, ObservationArchive(path).stats):
        with pytest.raises(ArchiveError, match="earlier development schema") as error:
            action()
        assert "different path" in str(error.value)
        assert path.name not in str(error.value)
        assert path.read_bytes() == original


def test_historical_chunk_receipts_and_availability(
    archive: ObservationArchive,
) -> None:
    chunk = HistoricalChunk(
        "fictional-dataset", "1.0", STATION.identity, VALID, FIRST, ("ta",)
    )
    archive.ingest([STATION], [READING], station_retrieved_at=FIRST)
    historical = replace(READING, retrieved_at=None, value=1)
    assert not archive.completed_chunks([chunk])
    with pytest.raises(ArchiveError, match="scope"):
        archive.import_chunk(
            chunk, [historical, replace(historical, valid_at=FIRST)], imported_at=LATER
        )
    assert not archive.completed_chunks([chunk])
    assert archive.stats().observation_retrievals == 1
    assert archive.import_chunk(
        chunk, [historical], imported_at=LATER, fingerprint="a" * 64
    )
    assert archive.completed_chunks([chunk]) == {chunk}
    assert (
        archive.import_chunk(
            chunk, [historical], imported_at=LAST, fingerprint="a" * 64, refresh=True
        )
        is None
    )
    restored = replace(READING, retrieved_at=LATER)
    archive.ingest([], [restored])
    assert archive.import_chunk(
        chunk,
        [replace(historical, value=0)],
        imported_at=LATER,
        fingerprint="b" * 64,
        refresh=True,
    )
    before = archive.query_observations(STATION.identity, as_of=FIRST, history=True)
    assert [row.observation.value for row in before] == [0]
    rows = archive.query_observations(STATION.identity, as_of=LATER, history=True)
    assert [row.observation.value for row in rows] == [0, 1, 0]
    assert rows[0].station_metadata == ArchivedStationMetadata(STATION, FIRST)
    assert rows[0].last_available_at == LATER
    assert rows[1].station_metadata is rows[2].station_metadata is None
    assert rows[1].last_retrieved_at is None
    assert rows[1].last_import is not None
    assert rows[1].last_import.published_at is None
    assert rows[1].last_available_at == rows[2].first_available_at == LATER
    assert (
        archive.query_observations(STATION.identity, history=True, limit=1, offset=1)
        == rows[1:2]
    )
    assert archive.query_observations(STATION.identity) == rows[-1:]
    assert archive.stats().observation_revisions == 3


def test_successful_empty_chunk_and_identity_only_station(
    archive: ObservationArchive,
) -> None:
    chunk = HistoricalChunk(
        "fictional-dataset", "1.0", STATION.identity, VALID, FIRST, ("ta",)
    )
    assert archive.import_chunk(chunk, [], imported_at=FIRST, acquired_at=FIRST)
    assert archive.completed_chunks([chunk]) == {chunk}
    assert (
        archive.import_chunk(chunk, [READING], imported_at=LAST, acquired_at=FIRST)
        is None
    )
    assert archive.stats().observations == 0
    assert archive.import_chunk(
        chunk, [READING], imported_at=LAST, acquired_at=FIRST, refresh=True
    )
    assert archive.station_history(STATION.identity) == []
    assert archive.query_observations(STATION.identity, as_of=LATER) == []
    (row,) = archive.query_observations(STATION.identity, as_of=LAST)
    assert row.station_metadata is None
    assert row.last_retrieved_at == FIRST
    assert row.last_available_at == LAST
    assert archive.stats().stations == 1
    assert archive.list_station_entries() == [(STATION.identity, None)]
    with sqlite3.connect(archive.path) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_unchanged_artifact_overlapping_scope_preserves_single_receipt_and_metadata(
    archive: ObservationArchive,
) -> None:
    chunk = HistoricalChunk(
        "fictional-dataset", "1.0", STATION.identity, VALID, FIRST, ("ta",)
    )
    extended = replace(chunk, end=LATER)
    assert archive.import_chunk(
        chunk,
        [READING],
        acquired_at=FIRST,
        imported_at=LATER,
        fingerprint="a" * 64,
        metadata=ArchivedStationMetadata(STATION, FIRST),
    )
    result = archive.import_chunk(
        extended,
        [READING],
        acquired_at=FIRST,
        imported_at=LAST,
        fingerprint="a" * 64,
    )
    assert result is not None and result.retrievals_added == 0
    assert archive.completed_chunks([chunk, extended]) == {chunk, extended}
    with pytest.raises(ArchiveError, match="same source artifact"):
        archive.import_chunk(
            replace(chunk, end=LAST),
            [replace(READING, value=42)],
            acquired_at=FIRST,
            imported_at=LAST,
            fingerprint="a" * 64,
        )
    archive.ingest(
        [replace(STATION, display_name="Later name")], [], station_retrieved_at=LAST
    )
    (row,) = archive.query_observations(STATION.identity, history=True)
    assert row.station_metadata == ArchivedStationMetadata(STATION, FIRST)
    assert row.last_available_at == LATER
    assert archive.stats().observation_retrievals == 1


def test_ingest_rejects_retrieval_before_validity_and_rolls_back(
    archive: ObservationArchive,
) -> None:
    offset = timezone(timedelta(hours=2))
    at_retrieval = replace(
        READING,
        valid_at=FIRST.astimezone(offset),
        aggregation=ObservationAggregation.INSTANT,
    )
    invalid = replace(
        READING,
        valid_at=FIRST + timedelta(microseconds=1),
        retrieved_at=FIRST.astimezone(offset),
        value=None,
        quality=ObservationQuality.MISSING,
    )
    with pytest.raises(ArchiveError) as error:
        archive.ingest([STATION], [at_retrieval, invalid], station_retrieved_at=FIRST)
    assert str(error.value) == "Observation validity must be at or before retrieval."
    stats = archive.lightweight_stats()
    assert stats.stations == stats.observations == stats.observation_retrievals == 0
    assert (
        archive.ingest(
            [STATION], [at_retrieval], station_retrieved_at=FIRST
        ).retrievals_added
        == 1
    )


def test_schema_v1_preserves_a_legacy_future_validity_on_read(
    archive: ObservationArchive,
) -> None:
    archive.ingest([STATION], [READING], station_retrieved_at=FIRST)
    legacy_valid_at = FIRST + timedelta(minutes=5)
    with sqlite3.connect(archive.path) as connection:
        # Reproduce the row written by a schema-v1 writer before the ingest check.
        connection.execute(
            "UPDATE observations SET valid_at = ?", (legacy_valid_at.isoformat(),)
        )
        assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []

    reopened = ObservationArchive(archive.path)
    assert reopened.lightweight_stats().schema_version == 1
    for history in (False, True):
        (row,) = reopened.query_observations(
            STATION.identity, start=FIRST, end=LAST, as_of=FIRST, history=history
        )
        assert row.observation == replace(READING, valid_at=legacy_valid_at)
        assert row.first_retrieved_at == row.last_retrieved_at == FIRST
