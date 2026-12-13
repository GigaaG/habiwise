from collections.abc import Mapping
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from habiwise.application import (
    CapabilityConfig,
    CapabilityPort,
    IntegrationConfig,
    discover_capabilities,
)
from habiwise.domain import (
    Availability,
    CapabilityId,
    CapabilityReading,
    CapabilityType,
    DeviceId,
    IntegrationId,
    Location,
    Observation,
    Unit,
)
from habiwise.simulator import SimulatedCapabilityPort

HOUSE = IntegrationId("house")
OTHER = IntegrationId("other")
DISABLED = IntegrationId("disabled")
NOW = datetime(2026, 1, 1, tzinfo=UTC)
TEMPERATURE = CapabilityType.TEMPERATURE
HUMIDITY = CapabilityType.RELATIVE_HUMIDITY


def capability_id(
    channel: str, device: str = "multisensor", integration: IntegrationId = HOUSE
) -> CapabilityId:
    return CapabilityId(DeviceId(integration, device), channel)


def config(
    source: CapabilityId,
    kind: CapabilityType = TEMPERATURE,
    location: str = "living-room",
    *,
    enabled: bool = True,
) -> CapabilityConfig:
    return CapabilityConfig(source, kind, Location(location), enabled=enabled)


def temperature(source: CapabilityId, value: float = 21.5) -> CapabilityReading:
    return CapabilityReading(
        Availability.AVAILABLE,
        Observation(source, TEMPERATURE, value, Unit.CELSIUS, NOW),
    )


def test_identities_are_scoped_and_stable() -> None:
    primary = capability_id("probe")
    assert primary == capability_id("probe")
    assert (
        len(
            {
                primary,
                capability_id("secondary"),
                capability_id("probe", device="hall-sensor"),
                capability_id("probe", integration=OTHER),
            }
        )
        == 4
    )


def test_discovery_keeps_each_configured_capability_and_honest_availability() -> None:
    primary = capability_id("probe")
    secondary = capability_id("secondary")
    humidity = capability_id("humidity")
    hall = capability_id("probe", device="hall-sensor")
    disabled = capability_id("disabled")
    unconfigured = capability_id("unconfigured")
    offline = capability_id("probe", device="offline-sensor")
    unknown = capability_id("probe", device="unknown-sensor")
    disabled_integration = capability_id("probe", integration=DISABLED)

    enabled_configs = (
        config(primary),
        config(secondary, location="outside"),
        config(humidity, HUMIDITY),
        config(hall, location="hall"),
        config(offline),
        config(unknown),
    )
    humidity_reading = CapabilityReading(
        Availability.AVAILABLE,
        Observation(humidity, HUMIDITY, 48, Unit.PERCENT, NOW),
    )
    port = SimulatedCapabilityPort(
        {
            HOUSE: {
                primary: temperature(primary),
                secondary: temperature(secondary),
                humidity: humidity_reading,
                hall: temperature(hall, 0),
                disabled: temperature(disabled),
                unconfigured: temperature(unconfigured),
                offline: CapabilityReading(Availability.UNAVAILABLE),
            },
            DISABLED: {disabled_integration: temperature(disabled_integration)},
        }
    )

    result = discover_capabilities(
        (
            IntegrationConfig(
                HOUSE, (*enabled_configs, config(disabled, enabled=False))
            ),
            IntegrationConfig(DISABLED, (config(disabled_integration),), enabled=False),
        ),
        port,
    )

    assert result.failures == ()
    assert tuple(item.capability for item in result.capabilities) == enabled_configs
    assert tuple(item.reading for item in result.capabilities) == (
        temperature(primary),
        temperature(secondary),
        humidity_reading,
        temperature(hall, 0),
        CapabilityReading(Availability.UNAVAILABLE),
        CapabilityReading(Availability.UNKNOWN),
    )


class FailingPort:
    def __init__(self) -> None:
        self.calls: list[IntegrationId] = []

    def read_capabilities(
        self, integration: IntegrationId
    ) -> Mapping[CapabilityId, CapabilityReading]:
        self.calls.append(integration)
        if integration == HOUSE:
            raise ConnectionError("simulated failure")
        source = capability_id("probe", integration=integration)
        return {source: temperature(source)}


def test_integration_failure_keeps_configured_sources_and_allows_other_integrations() -> (
    None
):
    first = config(capability_id("probe"))
    second = config(capability_id("probe", integration=OTHER))
    disabled = config(capability_id("probe", integration=DISABLED))
    port = FailingPort()

    result = discover_capabilities(
        (
            IntegrationConfig(HOUSE, (first,)),
            IntegrationConfig(DISABLED, (disabled,), enabled=False),
            IntegrationConfig(OTHER, (second,)),
            IntegrationConfig(IntegrationId("empty"), ()),
            IntegrationConfig(
                IntegrationId("all-disabled"),
                (
                    config(
                        capability_id(
                            "probe", integration=IntegrationId("all-disabled")
                        ),
                        enabled=False,
                    ),
                ),
            ),
        ),
        port,
    )

    assert port.calls == [HOUSE, OTHER]
    assert len(result.failures) == 1
    assert result.failures[0].integration == HOUSE
    assert result.failures[0].reason == "ConnectionError"
    assert tuple(item.capability for item in result.capabilities) == (first, second)
    assert result.capabilities[0].reading == CapabilityReading(Availability.UNKNOWN)
    assert result.capabilities[1].reading == temperature(second.id)


def test_discovery_rejects_duplicate_and_out_of_scope_configuration() -> None:
    configured = config(capability_id("probe"))
    with pytest.raises(ValueError, match="Duplicate capability"):
        IntegrationConfig(HOUSE, (configured, configured))
    with pytest.raises(ValueError, match="integration"):
        IntegrationConfig(OTHER, (configured,))

    port = FailingPort()
    integration = IntegrationConfig(HOUSE, (configured,))
    with pytest.raises(ValueError, match="Duplicate integration"):
        discover_capabilities((integration, integration), port)
    assert port.calls == []


@pytest.mark.parametrize("wrong_source", [True, False])
def test_mismatched_adapter_observation_is_an_explicit_failure(
    wrong_source: bool,
) -> None:
    source = capability_id("probe")
    observation = (
        Observation(capability_id("other-probe"), TEMPERATURE, 21, Unit.CELSIUS, NOW)
        if wrong_source
        else Observation(source, HUMIDITY, 48, Unit.PERCENT, NOW)
    )
    port = SimulatedCapabilityPort(
        {HOUSE: {source: CapabilityReading(Availability.AVAILABLE, observation)}}
    )

    result = discover_capabilities((IntegrationConfig(HOUSE, (config(source),)),), port)

    assert len(result.failures) == 1
    assert result.failures[0].integration == HOUSE
    assert result.capabilities[0].reading == CapabilityReading(Availability.UNKNOWN)


def test_simulator_port_returns_repeatable_isolated_snapshots() -> None:
    first = capability_id("probe")
    second = capability_id("probe", integration=OTHER)
    readings = {first: temperature(first)}
    port: CapabilityPort = SimulatedCapabilityPort(
        {HOUSE: readings, OTHER: {second: temperature(second, 19)}}
    )
    readings.clear()

    assert port.read_capabilities(HOUSE) == {first: temperature(first)}
    assert port.read_capabilities(OTHER) == {second: temperature(second, 19)}
    assert port.read_capabilities(HOUSE) == {first: temperature(first)}
    with pytest.raises(LookupError):
        port.read_capabilities(DISABLED)


def test_observation_normalizes_aware_instants_to_utc() -> None:
    offset = timezone(timedelta(hours=2))
    local_time = datetime(2026, 1, 1, 2, tzinfo=offset)
    observation = Observation(
        capability_id("probe"), TEMPERATURE, -12, Unit.CELSIUS, local_time
    )
    assert observation.observed_at == NOW
    assert observation.observed_at.tzinfo is UTC


@pytest.mark.parametrize(
    ("kind", "value", "unit", "observed_at"),
    [
        (TEMPERATURE, float("nan"), Unit.CELSIUS, NOW),
        (TEMPERATURE, float("inf"), Unit.CELSIUS, NOW),
        (TEMPERATURE, float("-inf"), Unit.CELSIUS, NOW),
        (TEMPERATURE, True, Unit.CELSIUS, NOW),
        (TEMPERATURE, None, Unit.CELSIUS, NOW),
        (TEMPERATURE, "21", Unit.CELSIUS, NOW),
        (TEMPERATURE, 21, Unit.PERCENT, NOW),
        (TEMPERATURE, 21, "°C", NOW),
        (TEMPERATURE, -274, Unit.CELSIUS, NOW),
        (HUMIDITY, 40, Unit.CELSIUS, NOW),
        (HUMIDITY, -1, Unit.PERCENT, NOW),
        (HUMIDITY, 101, Unit.PERCENT, NOW),
        (TEMPERATURE, 21, Unit.CELSIUS, datetime(2026, 1, 1)),
    ],
)
def test_invalid_observations_are_rejected(
    kind: CapabilityType, value: Any, unit: Any, observed_at: datetime
) -> None:
    with pytest.raises(ValueError):
        Observation(capability_id("probe"), kind, value, unit, observed_at)


@pytest.mark.parametrize("value", [0, 100])
def test_relative_humidity_accepts_both_endpoints(value: int) -> None:
    observation = Observation(
        capability_id("humidity"), HUMIDITY, value, Unit.PERCENT, NOW
    )
    assert observation.value == value


@pytest.mark.parametrize(
    "availability", [Availability.UNAVAILABLE, Availability.UNKNOWN]
)
def test_absent_availability_cannot_carry_an_observation(
    availability: Availability,
) -> None:
    reading = temperature(capability_id("probe"))
    with pytest.raises(ValueError):
        CapabilityReading(availability, reading.observation)
    assert CapabilityReading(Availability.AVAILABLE).observation is None
