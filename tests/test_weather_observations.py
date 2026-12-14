from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from habiwise.home import Coordinates
from habiwise.weather import Aggregation, WeatherVariable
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

VALID_AT = datetime(2026, 12, 14, 8, tzinfo=UTC)
RETRIEVED_AT = VALID_AT + timedelta(minutes=2)
STATION = StationIdentity("example-network", "0007")


def _station() -> WeatherStation:
    return WeatherStation(STATION, "Fictional Ridge", Coordinates(28.125, -41.25))


def _observation(value: int | float | None = 0) -> WeatherObservation:
    return WeatherObservation(
        STATION, WeatherVariable.TEMPERATURE, value, VALID_AT, RETRIEVED_AT
    )


@pytest.mark.parametrize("classification", list(StationClassification))
def test_station_identity_is_scoped_to_its_provider(
    classification: StationClassification,
) -> None:
    station = replace(_station(), classification=classification)
    assert station.identity == StationIdentity("example-network", "0007")
    assert station.identity != StationIdentity("other-network", "0007")
    assert station.classification is classification
    assert _observation().quality is ObservationQuality.UNKNOWN


def test_station_metadata_distinguishes_origin_and_absence() -> None:
    station = _station()
    assert station.classification is StationClassification.UNKNOWN
    assert station.supported_variables.origin is MetadataOrigin.UNKNOWN
    assert station.supported_variables.value is None

    known = replace(
        station,
        elevation_m=StationMetadata(MetadataOrigin.REPORTED, -3.2),
        country_code=StationMetadata(MetadataOrigin.ABSENT),
        region=StationMetadata(MetadataOrigin.INFERRED, "Fictional Region"),
        reporting_interval=StationMetadata(
            MetadataOrigin.REPORTED, timedelta(minutes=5)
        ),
        supported_variables=StationMetadata(MetadataOrigin.REPORTED, frozenset()),
    )
    assert known.elevation_m.value == -3.2
    assert known.country_code.origin is MetadataOrigin.ABSENT
    assert known.region.origin is MetadataOrigin.INFERRED
    assert known.reporting_interval.value == timedelta(minutes=5)
    assert known.supported_variables.value == frozenset()


def test_observation_instants_and_interval_boundaries_are_normalized_to_utc() -> None:
    offset = timezone(timedelta(hours=5, minutes=30))
    start = VALID_AT - timedelta(minutes=10)
    observation = replace(
        _observation(12),
        valid_at=VALID_AT.astimezone(offset),
        retrieved_at=RETRIEVED_AT.astimezone(offset),
        aggregation=ObservationAggregation.MEAN,
        interval=MeasurementInterval(
            start.astimezone(offset), VALID_AT.astimezone(offset)
        ),
    )
    assert observation.valid_at == VALID_AT
    assert observation.retrieved_at == RETRIEVED_AT
    assert observation.interval == MeasurementInterval(start, VALID_AT)
    assert observation.interval is not None
    for instant in (
        observation.valid_at,
        observation.retrieved_at,
        observation.interval.start,
        observation.interval.end,
    ):
        assert instant is not None
        assert instant.tzinfo is UTC


def test_partially_known_interval_does_not_infer_boundaries() -> None:
    interval = MeasurementInterval(duration=timedelta(minutes=5))
    observation = replace(
        _observation(),
        interval=interval,
        aggregation=ObservationAggregation.MAXIMUM,
    )
    assert observation.interval == interval
    assert interval.start is interval.end is None
    assert MeasurementInterval(end=VALID_AT).duration is None
    assert _observation().interval is None
    assert _observation().aggregation is ObservationAggregation.UNKNOWN


def test_precipitation_amount_intensity_and_counter_have_distinct_meanings() -> None:
    amount = replace(
        _observation(3),
        variable=WeatherVariable.PRECIPITATION,
        aggregation=ObservationAggregation.SUM,
    )
    intensity = replace(
        _observation(3),
        variable=ObservationVariable.PRECIPITATION_INTENSITY,
        aggregation=ObservationAggregation.RATE,
    )
    cumulative = replace(
        _observation(3),
        variable=ObservationVariable.CUMULATIVE_PRECIPITATION,
        aggregation=ObservationAggregation.CUMULATIVE,
    )
    assert amount.unit == cumulative.unit == "mm"
    assert intensity.unit == "mm/h"
    assert len({amount.variable, intensity.variable, cumulative.variable}) == 3
    assert amount.value == intensity.value == cumulative.value == 3
    assert WeatherVariable.PRECIPITATION.aggregation is Aggregation.PRECEDING_SUM


def test_missing_values_are_distinct_from_zero() -> None:
    assert _observation().value == 0
    assert _observation().quality is ObservationQuality.UNKNOWN
    missing = replace(_observation(None), quality=ObservationQuality.MISSING)
    assert missing.value is None
    assert _observation(None).quality is ObservationQuality.UNKNOWN
    with pytest.raises(ValueError, match="missing"):
        replace(_observation(), quality=ObservationQuality.MISSING)


@pytest.mark.parametrize(
    "quality",
    [
        ObservationQuality.VERIFIED,
        ObservationQuality.PROVISIONAL,
        ObservationQuality.SUSPECT,
        ObservationQuality.INVALID,
        ObservationQuality.UNKNOWN,
    ],
)
def test_quality_preserves_value_and_original_flags(
    quality: ObservationQuality,
) -> None:
    flags = (("status", "  ?  "), ("sensor_flag", 9), ("estimated", False))
    observation = replace(
        _observation(12), quality=quality, provider_quality_flags=flags
    )
    assert observation.value == 12
    assert observation.quality is quality
    assert observation.provider_quality_flags == flags


@pytest.mark.parametrize("invalid", [float("inf"), float("-inf"), float("nan"), True])
def test_invalid_measurement_numbers_are_rejected(invalid: float) -> None:
    with pytest.raises(ValueError, match="finite"):
        _observation(invalid)
    with pytest.raises(ValueError, match="finite"):
        replace(
            _station(), elevation_m=StationMetadata(MetadataOrigin.REPORTED, invalid)
        )


def test_unusual_finite_measurements_are_preserved() -> None:
    assert _observation(-89.2).value == -89.2


def test_bad_identity_coordinates_and_metadata_are_rejected() -> None:
    with pytest.raises(ValueError, match="provider"):
        StationIdentity(" ", "0007")
    with pytest.raises(ValueError, match="station"):
        StationIdentity("network", "")
    with pytest.raises(ValueError, match="latitude"):
        replace(_station(), coordinates=Coordinates(91, 0))
    with pytest.raises(ValueError, match="longitude"):
        replace(_station(), coordinates=Coordinates(0, float("nan")))
    with pytest.raises(ValueError, match="positive"):
        replace(
            _station(),
            reporting_interval=StationMetadata(MetadataOrigin.REPORTED, timedelta()),
        )
    with pytest.raises(ValueError, match="metadata"):
        StationMetadata(MetadataOrigin.INFERRED)
    with pytest.raises(ValueError, match="metadata"):
        StationMetadata(MetadataOrigin.ABSENT, "unexpected")


def test_naive_instants_and_invalid_intervals_are_rejected() -> None:
    naive = VALID_AT.replace(tzinfo=None)
    with pytest.raises(ValueError, match="valid_at"):
        replace(_observation(), valid_at=naive)
    with pytest.raises(ValueError, match="retrieved_at"):
        replace(_observation(), retrieved_at=naive)
    with pytest.raises(ValueError, match="start"):
        MeasurementInterval(start=naive)
    with pytest.raises(ValueError, match="end"):
        MeasurementInterval(end=naive)
    with pytest.raises(ValueError, match="after"):
        MeasurementInterval(RETRIEVED_AT, VALID_AT)
    with pytest.raises(ValueError, match="positive"):
        MeasurementInterval(duration=timedelta())
    with pytest.raises(ValueError, match="duration"):
        MeasurementInterval(VALID_AT, RETRIEVED_AT, timedelta(minutes=5))


def test_precipitation_amount_cannot_report_a_rate_or_cumulative_total() -> None:
    amount = replace(_observation(), variable=WeatherVariable.PRECIPITATION)
    for aggregation in (ObservationAggregation.RATE, ObservationAggregation.CUMULATIVE):
        with pytest.raises(ValueError, match="precipitation"):
            replace(amount, aggregation=aggregation)


def test_contracts_and_nested_metadata_are_immutable() -> None:
    station = replace(
        _station(),
        supported_variables=StationMetadata(
            MetadataOrigin.REPORTED, frozenset({WeatherVariable.TEMPERATURE})
        ),
    )
    for record, field in (
        (station, "display_name"),
        (station.identity, "station_id"),
        (station.coordinates, "latitude"),
        (station.supported_variables, "value"),
        (_observation(), "value"),
        (MeasurementInterval(end=VALID_AT), "end"),
    ):
        with pytest.raises(FrozenInstanceError):
            setattr(record, field, None)
