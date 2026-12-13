from collections.abc import Mapping
from pathlib import Path

import pytest

from habiwise import startup
from habiwise.application import CapabilityPort, DiscoveryResult, IntegrationFailure
from habiwise.domain import Availability, CapabilityId, CapabilityReading, IntegrationId
from habiwise.simulator import SimulatedCapabilityPort
from habiwise.startup import ConfigurationError, discover_from_config


def integration(
    name: str = "house",
    value: str = "21.5",
    *,
    enabled: bool = True,
    capability_enabled: bool = True,
) -> str:
    return f"""
[[integrations]]
id = "{name}"
adapter = "simulated"
enabled = {str(enabled).lower()}

[[integrations.capabilities]]
device = "multisensor"
id = "probe"
type = "temperature"
location = "living room"
enabled = {str(capability_enabled).lower()}
value = {value}
"""


def write_config(tmp_path: Path, contents: str) -> Path:
    path = tmp_path / "household.local.toml"
    path.write_text(contents, encoding="utf-8")
    return path


@pytest.mark.parametrize("contents", ["", "integrations = []"])
def test_empty_configuration(tmp_path: Path, contents: str) -> None:
    assert discover_from_config(write_config(tmp_path, contents)) == DiscoveryResult(
        (), ()
    )


@pytest.mark.parametrize(
    ("old", "new", "field"),
    [
        ('id = "house"', "", "integrations[0].id"),
        ('id = "house"', 'id = " "', "integrations[0].id"),
        (
            'adapter = "simulated"',
            'adapter = "private-value"',
            "integrations[0].adapter",
        ),
        ('adapter = "simulated"', "adapter = 9", "integrations[0].adapter"),
        ("enabled = true", 'enabled = "private-value"', "integrations[0].enabled"),
        ('device = "multisensor"', "", "integrations[0].capabilities[0].device"),
        ('id = "probe"', 'id = " probe"', "integrations[0].capabilities[0].id"),
        (
            'type = "temperature"',
            'type = "private-value"',
            "integrations[0].capabilities[0].type",
        ),
        (
            'location = "living room"',
            'location = " "',
            "integrations[0].capabilities[0].location",
        ),
        (
            'location = "living room"',
            "location = 1",
            "integrations[0].capabilities[0].location",
        ),
        ("value = 21.5", "value = true", "integrations[0].capabilities[0].value"),
        ("value = 21.5", "value = inf", "integrations[0].capabilities[0].value"),
        ("value = 21.5", "value = -274", "integrations[0].capabilities[0].value"),
        (
            "value = 21.5",
            'availability = "unavailable"\nvalue = 21.5',
            "integrations[0].capabilities[0].value",
        ),
        (
            "value = 21.5",
            'availability = "private-value"',
            "integrations[0].capabilities[0].availability",
        ),
        (
            "value = 21.5",
            'private-value = "private-value"',
            "integrations[0].capabilities[0]",
        ),
    ],
)
def test_invalid_fields_are_actionable_and_redacted(
    tmp_path: Path, old: str, new: str, field: str
) -> None:
    path = write_config(tmp_path, integration().replace(old, new, 1))

    with pytest.raises(ConfigurationError) as error:
        discover_from_config(path)

    assert field in str(error.value)
    assert "private-value" not in str(error.value)


@pytest.mark.parametrize(
    ("contents", "field"),
    [
        ("integrations = 1", "integrations"),
        ("integrations = [1]", "integrations[0]"),
        (
            '[[integrations]]\nid = "a"\nadapter = "simulated"',
            "integrations[0].capabilities",
        ),
        (
            '[[integrations]]\nid = "a"\nadapter = "simulated"\ncapabilities = ["wrong"]',
            "integrations[0].capabilities[0]",
        ),
        ('private-value = "private-value"', "root"),
    ],
)
def test_invalid_table_shapes(tmp_path: Path, contents: str, field: str) -> None:
    with pytest.raises(ConfigurationError) as error:
        discover_from_config(write_config(tmp_path, contents))

    assert field in str(error.value)
    assert "private-value" not in str(error.value)


def test_toml_and_file_errors_are_redacted(tmp_path: Path) -> None:
    path = write_config(tmp_path, "private-value = 1\nprivate-value = 2\n")
    with pytest.raises(ConfigurationError, match="TOML.*line 2") as error:
        discover_from_config(path)
    assert "private-value" not in str(error.value)

    path.write_bytes(b"\xff")
    with pytest.raises(ConfigurationError, match="UTF-8"):
        discover_from_config(path)

    with pytest.raises(ConfigurationError, match="read"):
        discover_from_config(tmp_path / "missing.toml")


def test_duplicate_integration_ids_include_disabled_entries(tmp_path: Path) -> None:
    contents = integration() + integration(enabled=False)
    with pytest.raises(ConfigurationError, match=r"integrations\[1\]\.id.*duplicate"):
        discover_from_config(write_config(tmp_path, contents))


def test_duplicate_capability_ids_include_disabled_entries(tmp_path: Path) -> None:
    first = integration()
    second = integration(capability_enabled=False)
    contents = first + second[second.index("[[integrations.capabilities]]") :]
    with pytest.raises(ConfigurationError, match=r"capabilities\[1\]\.id.*duplicate"):
        discover_from_config(write_config(tmp_path, contents))


def test_same_capability_id_can_be_reused_on_another_device(tmp_path: Path) -> None:
    first = integration()
    second = first[first.index("[[integrations.capabilities]]") :].replace(
        "multisensor", "hall-sensor"
    )
    result = discover_from_config(write_config(tmp_path, first + second))

    assert [item.capability.id.device.local_id for item in result.capabilities] == [
        "multisensor",
        "hall-sensor",
    ]


def spy_on_simulator(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []

    class Adapter:
        def __init__(
            self,
            snapshots: Mapping[IntegrationId, Mapping[CapabilityId, CapabilityReading]],
        ) -> None:
            (integration_id,) = snapshots
            name = integration_id.name
            calls.append(("initialize", name))
            if name == "startup-error":
                raise OSError("private-value")
            self.port: CapabilityPort = SimulatedCapabilityPort(snapshots)
            self.integration = integration_id

        def read_capabilities(
            self, integration: IntegrationId
        ) -> Mapping[CapabilityId, CapabilityReading]:
            assert integration == self.integration
            calls.append(("read", integration.name))
            if integration.name == "read-error":
                raise ConnectionError("private-value")
            return self.port.read_capabilities(integration)

    monkeypatch.setitem(
        startup._ADAPTER_FACTORIES,
        "simulated",
        Adapter,
    )
    return calls


def test_entire_file_is_validated_before_initialization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = spy_on_simulator(monkeypatch)
    contents = integration() + integration("disabled", enabled=False).replace(
        '"simulated"', '"private-value"'
    )

    with pytest.raises(ConfigurationError, match=r"integrations\[1\]\.adapter"):
        discover_from_config(write_config(tmp_path, contents))
    assert calls == []


def test_routing_isolation_and_disabled_initialization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = spy_on_simulator(monkeypatch)
    path = write_config(
        tmp_path,
        integration()
        + integration("unused", enabled=False)
        + integration("all-disabled", capability_enabled=False)
        + integration("startup-error")
        + integration("read-error")
        + integration("garden", "8"),
    )

    result = discover_from_config(path)

    assert calls == [
        ("initialize", "house"),
        ("read", "house"),
        ("initialize", "startup-error"),
        ("initialize", "read-error"),
        ("read", "read-error"),
        ("initialize", "garden"),
        ("read", "garden"),
    ]
    assert result.failures == (
        IntegrationFailure(IntegrationId("startup-error"), "OSError"),
        IntegrationFailure(IntegrationId("read-error"), "ConnectionError"),
    )
    first, startup_failed, read_failed, last = result.capabilities
    assert first.reading.observation is not None
    assert first.reading.observation.value == 21.5
    assert last.reading.observation is not None
    assert last.reading.observation.value == 8
    for failed in (startup_failed, read_failed):
        assert failed.reading == CapabilityReading(Availability.UNKNOWN)
