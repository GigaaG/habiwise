"""Deterministic in-memory adapter for capability snapshots."""

from collections.abc import Mapping

from habiwise.domain import CapabilityId, CapabilityReading, IntegrationId


class SimulatedCapabilityPort:
    def __init__(
        self,
        snapshots: Mapping[IntegrationId, Mapping[CapabilityId, CapabilityReading]],
    ) -> None:
        self._snapshots = {
            integration: dict(readings) for integration, readings in snapshots.items()
        }

    def read_capabilities(
        self, integration: IntegrationId
    ) -> Mapping[CapabilityId, CapabilityReading]:
        return self._snapshots[integration].copy()
