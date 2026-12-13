"""Run a local capability discovery example with python -m habiwise.example."""

from datetime import UTC, datetime

from habiwise.application import (
    CapabilityConfig,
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


def main() -> None:
    home = IntegrationId("home")
    multisensor = DeviceId(home, "multisensor")
    living_room = Location("living room")
    temperature = CapabilityType.TEMPERATURE

    indoor = CapabilityConfig(
        CapabilityId(multisensor, "indoor"), temperature, living_room
    )
    outdoor = CapabilityConfig(
        CapabilityId(multisensor, "outdoor"), temperature, Location("garden")
    )
    humidity = CapabilityConfig(
        CapabilityId(multisensor, "humidity"),
        CapabilityType.RELATIVE_HUMIDITY,
        living_room,
    )
    hall = CapabilityConfig(
        CapabilityId(DeviceId(home, "hall-sensor"), "indoor"),
        temperature,
        Location("hall"),
    )
    offline = CapabilityConfig(
        CapabilityId(DeviceId(home, "attic-sensor"), "indoor"),
        temperature,
        Location("attic"),
    )
    disabled = CapabilityConfig(
        CapabilityId(multisensor, "spare"), temperature, living_room, enabled=False
    )
    observed_at = datetime(2026, 1, 1, 12, tzinfo=UTC)
    samples = (
        (indoor, 21.5, Unit.CELSIUS),
        (outdoor, 8.0, Unit.CELSIUS),
        (humidity, 48.0, Unit.PERCENT),
        (hall, 19.0, Unit.CELSIUS),
        (disabled, 20.0, Unit.CELSIUS),
    )
    readings = {
        item.id: CapabilityReading(
            Availability.AVAILABLE,
            Observation(item.id, item.kind, value, unit, observed_at),
        )
        for item, value, unit in samples
    }
    readings[offline.id] = CapabilityReading(Availability.UNAVAILABLE)
    simulator = SimulatedCapabilityPort({home: readings})
    result = discover_capabilities(
        (
            IntegrationConfig(
                home, (indoor, outdoor, humidity, hall, offline, disabled)
            ),
        ),
        simulator,
    )

    for item in result.capabilities:
        capability, reading = item.capability, item.reading
        source = capability.id
        print(
            f"{source.device.integration.name}/{source.device.local_id}/{source.local_id} "
            f"({capability.location.name}, {capability.kind.value}) "
            f"{reading.availability.value}",
            end="",
        )
        observation = reading.observation
        if observation is not None:
            print(
                f" {observation.value:g} {observation.unit.value}"
                f" at {observation.observed_at.isoformat()}",
                end="",
            )
        print()
    for failure in result.failures:
        print(f"{failure.integration.name} discovery failed ({failure.reason})")


if __name__ == "__main__":
    main()
