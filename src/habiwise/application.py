"""Discover configured measurement capabilities through a vendor-neutral port."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from habiwise.domain import (
    Availability,
    CapabilityId,
    CapabilityReading,
    CapabilityType,
    IntegrationId,
    Location,
)


class CapabilityPort(Protocol):
    def read_capabilities(
        self, integration: IntegrationId
    ) -> Mapping[CapabilityId, CapabilityReading]:
        """Read an integration snapshot. Omit unknown readings and raise on failure."""
        ...


@dataclass(frozen=True)
class CapabilityConfig:
    id: CapabilityId
    kind: CapabilityType
    location: Location
    enabled: bool = True


@dataclass(frozen=True)
class IntegrationConfig:
    id: IntegrationId
    capabilities: tuple[CapabilityConfig, ...]
    enabled: bool = True

    def __post_init__(self) -> None:
        ids = {capability.id for capability in self.capabilities}
        if len(ids) != len(self.capabilities):
            raise ValueError("Duplicate capability identity in configuration")
        if any(capability_id.device.integration != self.id for capability_id in ids):
            raise ValueError("Capability identity belongs to a different integration")


@dataclass(frozen=True)
class DiscoveredCapability:
    capability: CapabilityConfig
    reading: CapabilityReading


@dataclass(frozen=True)
class IntegrationFailure:
    integration: IntegrationId
    reason: str


@dataclass(frozen=True)
class DiscoveryResult:
    capabilities: tuple[DiscoveredCapability, ...]
    failures: tuple[IntegrationFailure, ...]


_UNKNOWN_READING = CapabilityReading(Availability.UNKNOWN)


def discover_capabilities(
    integrations: Sequence[IntegrationConfig], port: CapabilityPort
) -> DiscoveryResult:
    if len({integration.id for integration in integrations}) != len(integrations):
        raise ValueError("Duplicate integration identity in configuration")

    capabilities: list[DiscoveredCapability] = []
    failures: list[IntegrationFailure] = []
    for integration in integrations:
        if not integration.enabled:
            continue
        enabled = tuple(item for item in integration.capabilities if item.enabled)
        if not enabled:
            continue
        try:
            snapshot = port.read_capabilities(integration.id)
            discovered = [_discover(item, snapshot) for item in enabled]
        except Exception as error:
            # Adapter errors are isolated here. Their messages may contain external data.
            failures.append(IntegrationFailure(integration.id, type(error).__name__))
            discovered = [
                DiscoveredCapability(item, _UNKNOWN_READING) for item in enabled
            ]
        capabilities.extend(discovered)
    return DiscoveryResult(tuple(capabilities), tuple(failures))


def _discover(
    capability: CapabilityConfig, snapshot: Mapping[CapabilityId, CapabilityReading]
) -> DiscoveredCapability:
    reading = snapshot.get(capability.id, _UNKNOWN_READING)
    observation = reading.observation
    if observation is not None and (
        observation.source != capability.id or observation.kind is not capability.kind
    ):
        raise ValueError("Observation does not match the configured capability")
    return DiscoveredCapability(capability, reading)
