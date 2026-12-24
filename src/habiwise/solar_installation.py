"""Local, provider-neutral description of a household photovoltaic installation.

The installation is read from a local TOML file. Every value that shapes the
forecast keeps its provenance (confirmed, derived, estimated or assumed), so a
later wizard can write the same file from imagery or building data and a user
can correct any value. Missing capacity, orientation or tilt is an error:
nothing is invented. Documented defaults exist only for loss and temperature
assumptions, and they are labelled `assumed`.

Angles: azimuth is clockwise from true north (north 0, east 90, south 180,
west 270). Tilt is measured from horizontal (0 flat, 90 vertical).
"""

import hashlib
import json
import math
import re
import tomllib
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path

from habiwise.startup import ConfigurationError

MAX_ARRAYS = 16
MAX_INVERTERS = 8
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
_ROOF_REF = re.compile(r"[0-9a-f]{8}")
_MAX_TEXT = 120

DEFAULT_SYSTEM_LOSS = 0.14
"""NREL PVWatts v5 default of 14.08 % (soiling, mismatch, wiring, availability, ...)."""
DEFAULT_TEMPERATURE_COEFFICIENT = -0.0035
DEFAULT_INVERTER_EFFICIENCY = 0.96
DEFAULT_ALBEDO = 0.2
DEFAULT_ELEVATION_M = 0.0


class Provenance(StrEnum):
    CONFIRMED = "confirmed"
    """Supplied or checked by the household (a measured or documented value)."""
    DERIVED = "derived"
    """Computed from geometry, imagery or building data, and reviewable."""
    ESTIMATED = "estimated"
    """A documented assumption, such as a typical roof pitch; not a measurement."""
    ASSUMED = "assumed"
    """A Habiwise default applied because the file did not say."""


class Mounting(StrEnum):
    OPEN_RACK = "open_rack"
    """Free air behind the modules: ground, flat-roof rack, balcony rail."""
    CLOSE_MOUNT = "close_mount"
    """Modules close to a surface with limited rear ventilation."""
    INSULATED_BACK = "insulated_back"
    """Modules integrated into or insulated from the surface behind them."""


class Shade(StrEnum):
    """What the household says about shade; recorded, not yet in the forecast."""

    NONE = "none"
    SOME = "some"


@dataclass(frozen=True, slots=True)
class Quantity:
    value: float
    source: Provenance
    basis: str | None = None


@dataclass(frozen=True, slots=True)
class Site:
    albedo: Quantity
    elevation_m: Quantity


@dataclass(frozen=True, slots=True)
class Inverter:
    id: str
    ac_rating_w: Quantity
    efficiency: Quantity


@dataclass(frozen=True, slots=True)
class PvArray:
    id: str
    name: str
    inverter: str
    capacity_wp: Quantity
    azimuth_deg: Quantity
    tilt_deg: Quantity
    mounting: Mounting
    mounting_source: Provenance
    system_loss: Quantity
    temperature_coefficient_per_k: Quantity
    shade: Shade | None = None
    """None when the household has not said."""
    roof_ref: str | None = None
    """Opaque mark of the roof face it was chosen on; it has no effect on output."""


@dataclass(frozen=True, slots=True)
class SolarInstallation:
    site: Site
    inverters: tuple[Inverter, ...]
    arrays: tuple[PvArray, ...]
    revision: int | None
    fingerprint: str
    """Short content hash of the parsed configuration; changes with any value."""

    @property
    def capacity_wp(self) -> float:
        return sum(array.capacity_wp.value for array in self.arrays)

    @property
    def ac_rating_w(self) -> float:
        return sum(inverter.ac_rating_w.value for inverter in self.inverters)

    def arrays_of(self, inverter: Inverter) -> tuple[PvArray, ...]:
        return tuple(array for array in self.arrays if array.inverter == inverter.id)


def load_installation(path: Path) -> SolarInstallation:
    """Read and validate a local solar installation file."""
    try:
        with path.open("rb") as file:
            table = tomllib.load(file)
    except OSError:
        raise ConfigurationError(
            "Cannot read the solar installation file. Check its path and permissions."
        ) from None
    except UnicodeDecodeError:
        raise ConfigurationError("The solar installation must be UTF-8 TOML.") from None
    except (tomllib.TOMLDecodeError, ValueError):
        raise ConfigurationError("Invalid solar installation TOML.") from None
    return parse_installation(table)


def parse_installation(table: Mapping[str, object]) -> SolarInstallation:
    _only(table, "the solar file", {"revision", "site", "inverters", "arrays"})
    revision = table.get("revision")
    if revision is not None and (
        type(revision) is not int or not 1 <= revision <= 1_000_000
    ):
        raise ConfigurationError("revision must be a whole number from 1.")
    site = _site(table.get("site", {}))
    inverters = tuple(
        _inverter(entry, f"inverters[{index}]")
        for index, entry in enumerate(
            _tables(table.get("inverters"), "inverters", MAX_INVERTERS)
        )
    )
    _unique([inverter.id for inverter in inverters], "inverters")
    known = {inverter.id for inverter in inverters}
    arrays = tuple(
        _array(entry, f"arrays[{index}]", known)
        for index, entry in enumerate(
            _tables(table.get("arrays"), "arrays", MAX_ARRAYS)
        )
    )
    _unique([array.id for array in arrays], "arrays")
    for inverter in inverters:
        if not any(array.inverter == inverter.id for array in arrays):
            raise ConfigurationError(f"Inverter {inverter.id} has no arrays.")
    return SolarInstallation(
        site, inverters, arrays, revision, _fingerprint(site, inverters, arrays)
    )


def _site(value: object) -> Site:
    if not isinstance(value, dict):
        raise ConfigurationError("site must be a table.")
    _only(value, "site", {"albedo", "elevation_m"})
    return Site(
        _quantity(
            value, "site", "albedo", 0.0, 1.0, default=DEFAULT_ALBEDO, required=False
        ),
        _quantity(
            value,
            "site",
            "elevation_m",
            -500.0,
            9000.0,
            default=DEFAULT_ELEVATION_M,
            required=False,
        ),
    )


def _inverter(entry: dict[str, object], path: str) -> Inverter:
    _only(entry, path, {"id", "ac_rating_w", "efficiency"})
    return Inverter(
        _identifier(entry, path),
        _quantity(entry, path, "ac_rating_w", 1.0, 1e8),
        _quantity(
            entry,
            path,
            "efficiency",
            0.8,
            1.0,
            default=DEFAULT_INVERTER_EFFICIENCY,
            required=False,
        ),
    )


def _array(entry: dict[str, object], path: str, inverters: set[str]) -> PvArray:
    _only(
        entry,
        path,
        {
            "id",
            "name",
            "inverter",
            "capacity_wp",
            "azimuth_deg",
            "tilt_deg",
            "mounting",
            "system_loss_fraction",
            "temperature_coefficient_per_k",
            "shade",
            "roof_ref",
        },
    )
    inverter = entry.get("inverter")
    if inverter not in inverters:
        raise ConfigurationError(f"{path}.inverter must name a configured inverter.")
    identifier = _identifier(entry, path)
    name = entry.get("name", identifier)
    if not isinstance(name, str) or not 1 <= len(name) <= _MAX_TEXT:
        raise ConfigurationError(f"{path}.name must be 1 to {_MAX_TEXT} characters.")
    mounting, mounting_source = _mounting(entry, path)
    return PvArray(
        identifier,
        name,
        str(inverter),
        _quantity(entry, path, "capacity_wp", 1.0, 1e7),
        _azimuth(entry, path),
        _quantity(entry, path, "tilt_deg", 0.0, 90.0),
        mounting,
        mounting_source,
        _quantity(
            entry,
            path,
            "system_loss_fraction",
            0.0,
            0.9,
            default=DEFAULT_SYSTEM_LOSS,
            required=False,
        ),
        _quantity(
            entry,
            path,
            "temperature_coefficient_per_k",
            -0.02,
            0.0,
            default=DEFAULT_TEMPERATURE_COEFFICIENT,
            required=False,
        ),
        _shade(entry, path),
        _roof_ref(entry, path),
    )


def _shade(entry: Mapping[str, object], path: str) -> Shade | None:
    value = entry.get("shade")
    if value is None:
        return None
    try:
        return Shade(str(value))
    except ValueError:
        options = ", ".join(item.value for item in Shade)
        raise ConfigurationError(f"{path}.shade must be one of {options}.") from None


def _roof_ref(entry: Mapping[str, object], path: str) -> str | None:
    value = entry.get("roof_ref")
    if value is None:
        return None
    if not isinstance(value, str) or _ROOF_REF.fullmatch(value) is None:
        raise ConfigurationError(f"{path}.roof_ref must be 8 hexadecimal digits.")
    return value


def _azimuth(entry: dict[str, object], path: str) -> Quantity:
    quantity = _quantity(entry, path, "azimuth_deg", 0.0, 360.0)
    if quantity.value >= 360.0:
        raise ConfigurationError(f"{path}.azimuth_deg must be from 0 up to 360.")
    return quantity


def _mounting(entry: dict[str, object], path: str) -> tuple[Mounting, Provenance]:
    value = entry.get("mounting")
    if value is None:
        return Mounting.CLOSE_MOUNT, Provenance.ASSUMED
    source = Provenance.CONFIRMED
    if isinstance(value, dict):
        _only(value, f"{path}.mounting", {"value", "source", "basis"})
        source = _source(value, f"{path}.mounting")
        _basis(value, f"{path}.mounting")
        value = value.get("value")
    try:
        return Mounting(str(value)), source
    except ValueError:
        options = ", ".join(item.value for item in Mounting)
        raise ConfigurationError(f"{path}.mounting must be one of {options}.") from None


def _quantity(
    table: Mapping[str, object],
    path: str,
    key: str,
    low: float,
    high: float,
    *,
    default: float | None = None,
    required: bool = True,
) -> Quantity:
    """A bare number is confirmed; a table carries its source and basis."""
    field = f"{path}.{key}"
    if key not in table:
        if required:
            raise ConfigurationError(f"{field} is required.")
        assert default is not None
        return Quantity(default, Provenance.ASSUMED)
    raw = table[key]
    source = Provenance.CONFIRMED
    basis = None
    if isinstance(raw, dict):
        _only(raw, field, {"value", "source", "basis"})
        source = _source(raw, field)
        basis = _basis(raw, field)
        raw = raw.get("value")
    if (
        isinstance(raw, bool)
        or not isinstance(raw, (int, float))
        or not math.isfinite(raw)
        or not low <= raw <= high
    ):
        raise ConfigurationError(f"{field} must be a number from {low:g} to {high:g}.")
    return Quantity(float(raw), source, basis)


def _source(table: Mapping[str, object], field: str) -> Provenance:
    try:
        source = Provenance(str(table.get("source")))
    except ValueError:
        source = Provenance.ASSUMED
    if source is Provenance.ASSUMED:
        raise ConfigurationError(
            f"{field}.source must be confirmed, derived or estimated."
        )
    return source


def _basis(table: Mapping[str, object], field: str) -> str | None:
    basis = table.get("basis")
    if basis is None:
        return None
    if not isinstance(basis, str) or not 1 <= len(basis) <= _MAX_TEXT:
        raise ConfigurationError(
            f"{field}.basis must be 1 to {_MAX_TEXT} characters of text."
        )
    return basis


def _identifier(entry: Mapping[str, object], path: str) -> str:
    value = entry.get("id")
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ConfigurationError(
            f"{path}.id must use a-z, 0-9 and '-', up to 32 characters."
        )
    return value


def _tables(value: object, path: str, limit: int) -> list[dict[str, object]]:
    if not isinstance(value, list) or not 1 <= len(value) <= limit:
        raise ConfigurationError(f"{path} needs 1 to {limit} tables.")
    for index, entry in enumerate(value):
        if not isinstance(entry, dict):
            raise ConfigurationError(f"{path}[{index}] must be a table.")
    return value


def _unique(identifiers: list[str], path: str) -> None:
    if len(set(identifiers)) != len(identifiers):
        raise ConfigurationError(f"{path} must have unique ids.")


def _only(table: Mapping[str, object], path: str, allowed: set[str]) -> None:
    if table.keys() - allowed:
        fields = ", ".join(sorted(allowed))
        raise ConfigurationError(f"{path} contains unsupported fields. Use {fields}.")


def _fingerprint(
    site: Site, inverters: tuple[Inverter, ...], arrays: tuple[PvArray, ...]
) -> str:
    text = json.dumps(
        asdict(site)
        | {"i": [asdict(i) for i in inverters], "a": [asdict(a) for a in arrays]},
        sort_keys=True,
    )
    return hashlib.sha256(text.encode()).hexdigest()[:12]
