"""Load local household configuration and wire startup capability discovery."""

import re
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from habiwise.application import (
    CapabilityConfig,
    CapabilityPort,
    DiscoveryResult,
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
from habiwise.home import (
    Coordinates,
    DutchAddress,
    HomeProfile,
    InternationalAddress,
    InvalidAddress,
)
from habiwise.home_cache import read_resolution
from habiwise.simulator import SimulatedCapabilityPort

type Snapshot = Mapping[CapabilityId, CapabilityReading]
type AdapterFactory = Callable[[Mapping[IntegrationId, Snapshot]], CapabilityPort]

_ADAPTER_FACTORIES: dict[str, AdapterFactory] = {"simulated": SimulatedCapabilityPort}
_SIMULATED_AT = datetime(2026, 1, 1, 12, tzinfo=UTC)
_SIMULATED_UNITS = {
    CapabilityType.TEMPERATURE: Unit.CELSIUS,
    CapabilityType.RELATIVE_HUMIDITY: Unit.PERCENT,
}


class ConfigurationError(ValueError):
    """The local startup configuration could not be read or validated."""


@dataclass(frozen=True)
class _ConfiguredIntegration:
    config: IntegrationConfig
    factory: AdapterFactory
    snapshot: Snapshot


class _IntegrationRouter:
    def __init__(self, integrations: tuple[_ConfiguredIntegration, ...]) -> None:
        self._integrations = {item.config.id: item for item in integrations}

    def read_capabilities(self, integration: IntegrationId) -> Snapshot:
        # Discovery reads each active integration once. Constructing here puts
        # initialization and the read inside its existing failure boundary.
        entry = self._integrations[integration]
        adapter = entry.factory({integration: entry.snapshot})
        return adapter.read_capabilities(integration)


def discover_from_config(path: Path) -> DiscoveryResult:
    """Validate the entire TOML file, then discover configured capabilities."""
    table = _read_configuration(path)
    if "home" in table:
        _parse_home(table["home"])
    integrations = _parse_integrations(table)
    return discover_capabilities(
        tuple(item.config for item in integrations), _IntegrationRouter(integrations)
    )


def load_home_profile(path: Path) -> HomeProfile | None:
    """Load the configured home and any matching local resolution without a lookup."""
    table = _read_configuration(path)
    if "home" not in table:
        return None
    profile = _parse_home(table["home"])
    if isinstance(profile.address, DutchAddress):
        return replace(profile, resolution=read_resolution(path, profile.address))
    return profile


def _read_configuration(path: Path) -> dict[str, object]:
    try:
        with path.open("rb") as file:
            table = tomllib.load(file)
    except OSError:
        raise ConfigurationError(
            "Cannot read the configuration file. Check its path and permissions."
        ) from None
    except UnicodeDecodeError:
        raise ConfigurationError("The TOML configuration must be UTF-8.") from None
    except tomllib.TOMLDecodeError as error:
        # Python 3.12 exposes the position only in the error message. Keep
        # just the positional suffix so parser details cannot expose input.
        position = re.search(
            r"\(at (?:line [0-9]+, column [0-9]+|end of document)\)$", str(error)
        )
        suffix = f" {position[0]}" if position else ""
        raise ConfigurationError(f"Invalid TOML syntax{suffix}.") from None
    except ValueError:
        raise ConfigurationError(
            "Invalid TOML value. Check numeric and date literals."
        ) from None

    _check_fields(table, "root", {"home", "integrations"})
    return table


def _parse_home(value: object) -> HomeProfile:
    table = _table(
        value, "home", {"country_code", "timezone", "address", "coordinates"}
    )
    country = table.get("country_code")
    if not isinstance(country, str) or not re.fullmatch(
        r"[A-Za-z]{2}", country.strip()
    ):
        raise ConfigurationError("home.country_code must be a two-letter country code.")
    country = country.strip().upper()

    timezone = _parse_timezone(_name(table, "home", "timezone"))
    address = _parse_address(table["address"], country) if "address" in table else None
    coordinates = None
    if "coordinates" in table:
        point = _table(
            table["coordinates"], "home.coordinates", {"latitude", "longitude"}
        )
        try:
            coordinates = Coordinates.parse(
                point.get("latitude"), point.get("longitude")
            )
        except ValueError as error:
            raise ConfigurationError(f"home.coordinates.{error}") from None
    return HomeProfile(country, timezone, address, coordinates)


def _parse_timezone(name: str) -> ZoneInfo:
    if name.startswith(("posix/", "right/")) or name in {"localtime", "posixrules"}:
        raise ConfigurationError("home.timezone must be an IANA timezone.")
    unavailable = "IANA timezone data is unavailable."
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        # A missing key and a missing database raise the same exception.
        try:
            ZoneInfo.no_cache("Etc/UTC")
        except (ZoneInfoNotFoundError, OSError, ValueError, EOFError):
            raise ConfigurationError(unavailable) from None
    except (OSError, EOFError):
        raise ConfigurationError(unavailable) from None
    except ValueError:
        pass
    raise ConfigurationError("home.timezone must be an IANA timezone.") from None


def _parse_address(value: object, country: str) -> DutchAddress | InternationalAddress:
    if country == "NL":
        fields = {
            "postal_code",
            "house_number",
            "house_letter",
            "house_number_addition",
        }
        table = _table(value, "home.address", fields)
        try:
            return DutchAddress.parse(
                table.get("postal_code"),
                table.get("house_number"),
                table.get("house_letter"),
                table.get("house_number_addition"),
            )
        except InvalidAddress as error:
            raise ConfigurationError(str(error)) from None

    fields = {"address_line", "postal_code", "locality", "region"}
    table = _table(value, "home.address", fields)
    if not table:
        raise ConfigurationError("home.address must have at least one address field.")
    return InternationalAddress(
        **{key: _name(table, "home.address", key) for key in table}
    )


def _table(value: object, path: str, fields: set[str]) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ConfigurationError(f"{path} must be a table.")
    _check_fields(value, path, fields)
    return value


def _parse_integrations(
    table: Mapping[str, object],
) -> tuple[_ConfiguredIntegration, ...]:
    integrations: list[_ConfiguredIntegration] = []
    integration_ids: set[IntegrationId] = set()
    for index, entry in enumerate(
        _tables(table.get("integrations", []), "integrations")
    ):
        field = f"integrations[{index}]"
        _check_fields(entry, field, {"id", "adapter", "enabled", "capabilities"})
        integration = IntegrationId(_name(entry, field, "id"))
        if integration in integration_ids:
            raise ConfigurationError(f"{field}.id is a duplicate integration ID.")
        integration_ids.add(integration)

        adapter_name = entry.get("adapter")
        if not isinstance(adapter_name, str) or adapter_name not in _ADAPTER_FACTORIES:
            supported = ", ".join(sorted(_ADAPTER_FACTORIES))
            raise ConfigurationError(f"{field}.adapter must be one of {supported}.")
        factory = _ADAPTER_FACTORIES[adapter_name]
        enabled = _enabled(entry, field)

        capabilities: list[CapabilityConfig] = []
        readings: dict[CapabilityId, CapabilityReading] = {}
        for capability_index, item in enumerate(
            _tables(entry.get("capabilities"), f"{field}.capabilities")
        ):
            item_field = f"{field}.capabilities[{capability_index}]"
            capability = _parse_capability(integration, item, item_field)
            if capability.id in readings:
                raise ConfigurationError(
                    f"{item_field}.id is a duplicate capability ID on this device."
                )
            readings[capability.id] = _parse_simulated_reading(
                capability, item, item_field
            )
            capabilities.append(capability)

        config = IntegrationConfig(integration, tuple(capabilities), enabled=enabled)
        integrations.append(_ConfiguredIntegration(config, factory, readings))
    return tuple(integrations)


def _check_fields(table: Mapping[str, object], path: str, allowed: set[str]) -> None:
    if table.keys() - allowed:
        fields = ", ".join(sorted(allowed))
        raise ConfigurationError(f"{path} contains unsupported fields. Use {fields}.")


def _tables(value: object, path: str) -> list[dict[str, object]]:
    if not isinstance(value, list):
        raise ConfigurationError(f"{path} must be an array of tables.")
    for index, entry in enumerate(value):
        if not isinstance(entry, dict):
            raise ConfigurationError(f"{path}[{index}] must be a table.")
    return value


def _name(table: Mapping[str, object], path: str, key: str) -> str:
    value = table.get(key)
    if not isinstance(value, str) or not value or value != value.strip():
        raise ConfigurationError(
            f"{path}.{key} must be a nonempty string without surrounding whitespace."
        )
    return value


def _enabled(table: Mapping[str, object], path: str) -> bool:
    value = table.get("enabled", True)
    if not isinstance(value, bool):
        raise ConfigurationError(f"{path}.enabled must be a boolean.")
    return value


def _parse_capability(
    integration: IntegrationId, table: Mapping[str, object], path: str
) -> CapabilityConfig:
    _check_fields(
        table,
        path,
        {"device", "id", "type", "location", "enabled", "availability", "value"},
    )
    device = DeviceId(integration, _name(table, path, "device"))
    source = CapabilityId(device, _name(table, path, "id"))
    try:
        kind = CapabilityType(table.get("type"))
    except ValueError:
        supported = ", ".join(item.value for item in CapabilityType)
        raise ConfigurationError(f"{path}.type must be one of {supported}.") from None

    return CapabilityConfig(
        source, kind, Location(_name(table, path, "location")), _enabled(table, path)
    )


def _parse_simulated_reading(
    capability: CapabilityConfig, table: Mapping[str, object], path: str
) -> CapabilityReading:
    default = Availability.AVAILABLE if "value" in table else Availability.UNKNOWN
    try:
        availability = Availability(table.get("availability", default.value))
    except ValueError:
        supported = ", ".join(item.value for item in Availability)
        raise ConfigurationError(
            f"{path}.availability must be one of {supported}."
        ) from None

    if "value" not in table:
        return CapabilityReading(availability)

    value = table["value"]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigurationError(f"{path}.value must be numeric.")
    if availability is not Availability.AVAILABLE:
        raise ConfigurationError(f"{path}.value requires available status.")

    try:
        observation = Observation(
            capability.id,
            capability.kind,
            float(value),
            _SIMULATED_UNITS[capability.kind],
            _SIMULATED_AT,
        )
    except (ValueError, OverflowError):
        raise ConfigurationError(
            f"{path}.value must be finite and within the range for {capability.kind.value}."
        ) from None
    return CapabilityReading(availability, observation)
