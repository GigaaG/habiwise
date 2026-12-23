"""Turn a reviewed wizard draft into the same solar file the CLI reads.

A draft is the JSON form of the installation: inverters and arrays whose values
carry their provenance. It is validated by `parse_installation`, so the wizard
cannot write anything the forecast would reject.
"""

import json
import math
from collections.abc import Mapping
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from habiwise.home import Coordinates
from habiwise.local_credentials import write_private_text
from habiwise.solar_forecast import forecast_solar
from habiwise.solar_geometry import SolarGeometry
from habiwise.solar_installation import (
    Mounting,
    Provenance,
    Quantity,
    SolarInstallation,
    load_installation,
    parse_installation,
)
from habiwise.startup import ConfigurationError

_ARRAY_KEPT = ("system_loss_fraction", "temperature_coefficient_per_k")


class Conflict(ConfigurationError):
    """The file changed while the wizard was open."""


def draft_of(installation: SolarInstallation) -> dict[str, object]:
    return {
        "inverters": [
            {"id": item.id, "ac_rating_w": _value(item.ac_rating_w)}
            for item in installation.inverters
        ],
        "arrays": [
            {
                "id": item.id,
                "name": item.name,
                "inverter": item.inverter,
                "mounting": item.mounting.value,
                "capacity_wp": _value(item.capacity_wp),
                "azimuth_deg": _value(item.azimuth_deg),
                "tilt_deg": _value(item.tilt_deg),
                "shade": item.shade.value if item.shade else "unknown",
                "roof_ref": item.roof_ref,
            }
            for item in installation.arrays
        ],
    }


def build_table(
    draft: Mapping[str, object], existing: SolarInstallation | None
) -> dict[str, object]:
    """The TOML table for `draft`, keeping settings the wizard does not show."""
    old_arrays = {item.id: item for item in existing.arrays} if existing else {}
    old_inverters = {item.id: item for item in existing.inverters} if existing else {}
    inverters = []
    for entry in _entries(draft, "inverters"):
        table = _pick(entry, ("id", "ac_rating_w"))
        kept = old_inverters.get(str(entry.get("id")))
        if kept and kept.efficiency.source is not Provenance.ASSUMED:
            table["efficiency"] = _value(kept.efficiency)
        inverters.append(table)
    arrays = []
    for entry in _entries(draft, "arrays"):
        table = _pick(
            entry,
            (
                "id",
                "name",
                "inverter",
                "mounting",
                "capacity_wp",
                "azimuth_deg",
                "tilt_deg",
                "shade",
                "roof_ref",
            ),
        )
        if table.get("shade") == "unknown":
            del table["shade"]
        if table.get("roof_ref") is None:
            table.pop("roof_ref", None)
        for key in ("capacity_wp", "azimuth_deg", "tilt_deg"):
            value = table.get(key)
            # Every geometry value must say where it came from.
            if not isinstance(value, dict):
                raise ConfigurationError(f"{key} needs a value and a source.")
        previous = old_arrays.get(str(entry.get("id")))
        if previous and table.get("mounting") == previous.mounting.value:
            _keep_mounting_source(table, previous.mounting, previous.mounting_source)
        if previous:
            for key, quantity in zip(
                _ARRAY_KEPT,
                (previous.system_loss, previous.temperature_coefficient_per_k),
                strict=True,
            ):
                if quantity.source is not Provenance.ASSUMED:
                    table[key] = _value(quantity)
        arrays.append(table)
    result: dict[str, object] = {"inverters": inverters, "arrays": arrays}
    if existing:
        site = {
            key: _value(quantity)
            for key, quantity in (
                ("albedo", existing.site.albedo),
                ("elevation_m", existing.site.elevation_m),
            )
            if quantity.source is not Provenance.ASSUMED
        }
        if site:
            result["site"] = site
    result["revision"] = min(
        ((existing.revision or 0) if existing else 0) + 1, 1_000_000
    )
    return result


def _keep_mounting_source(
    table: dict[str, object], mounting: Mounting, source: Provenance
) -> None:
    """An untouched mounting is not turned into one the household confirmed."""
    if source is Provenance.ASSUMED:
        del table["mounting"]
    elif source is not Provenance.CONFIRMED:
        table["mounting"] = {"value": mounting.value, "source": source.value}


def to_toml(table: Mapping[str, object]) -> str:
    lines = [
        "# Written by the Habiwise solar wizard. See docs/solar-forecast.md.",
        "# Azimuth is clockwise from true north; tilt is from horizontal.",
        f"revision = {table['revision']}",
    ]
    site = table.get("site")
    if isinstance(site, dict):
        lines += ["", "[site]", *(f"{k} = {_toml(v)}" for k, v in site.items())]
    for section in ("inverters", "arrays"):
        for entry in _entries(table, section):
            lines += ["", f"[[{section}]]"]
            lines += [f"{key} = {_toml(value)}" for key, value in entry.items()]
    return "\n".join(lines) + "\n"


def validate(
    draft: Mapping[str, object], existing: SolarInstallation | None
) -> SolarInstallation:
    return parse_installation(build_table(draft, existing))


def load_existing(path: Path) -> SolarInstallation | None:
    return load_installation(path) if path.exists() else None


def save(path: Path, draft: Mapping[str, object], base: str | None) -> str:
    """Write the reviewed draft; `base` is the fingerprint it was edited from.

    The previous file is kept beside the new one as `<name>.previous.local.toml`.
    """
    existing = load_existing(path)
    if (existing.fingerprint if existing else None) != base:
        raise Conflict("The solar file changed since the wizard loaded it.")
    table = build_table(draft, existing)
    installation = parse_installation(table)
    text = to_toml(table)
    if existing:
        write_private_text(
            path.with_name(
                path.name.removesuffix(".toml").removesuffix(".local")
                + ".previous.local.toml"
            ),
            path.read_text(encoding="utf-8"),
        )
    write_private_text(path, text)
    return installation.fingerprint


def preview(
    installation: SolarInstallation,
    coordinates: Coordinates,
    timezone: ZoneInfo,
    day: date,
) -> dict[str, object]:
    """Cloud-free production on one local date, per array and in total."""
    geometry = SolarGeometry(coordinates, timezone)
    noon = datetime.combine(day, time(12), timezone)
    forecast = forecast_solar(installation, geometry, None, noon)
    today = forecast.days[0]
    hours = [
        item
        for item in forecast.intervals
        if item.start.astimezone(timezone).date() == day
    ]
    return {
        "date": day.isoformat(),
        "total_kwh": today.clear_sky_energy_wh / 1000,
        "capacity_kwp": installation.capacity_wp / 1000,
        "ac_kw": installation.ac_rating_w / 1000,
        "clipped_kwh": sum(item.clear_sky.clipped_energy_wh for item in hours) / 1000,
        "hours": [item.start.astimezone(timezone).hour for item in hours],
        "total_w": [round(item.clear_sky.ac_power_w) for item in hours],
        "arrays": [
            {
                "id": array.id,
                "name": array.name,
                "kwh": today.arrays[index].clear_sky_ac_energy_wh / 1000,
                "w": [round(item.clear_sky.arrays[index].ac_power_w) for item in hours],
            }
            for index, array in enumerate(installation.arrays)
        ],
        "assumptions": [
            {
                "subject": item.subject,
                "name": item.name,
                "value": item.value,
                "unit": item.unit,
                "source": item.source.value,
            }
            for item in forecast.assumptions
        ],
    }


def _value(quantity: Quantity) -> dict[str, object]:
    value: dict[str, object] = {
        "value": quantity.value,
        "source": quantity.source.value,
    }
    if quantity.basis:
        value["basis"] = quantity.basis
    return value


def _entries(table: Mapping[str, object], key: str) -> list[dict[str, object]]:
    value = table.get(key)
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ConfigurationError(f"{key} must be a list of tables.")
    return value


def _pick(entry: Mapping[str, object], keys: tuple[str, ...]) -> dict[str, object]:
    return {key: entry[key] for key in keys if key in entry}


def _toml(value: object) -> str:
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{k} = {_toml(v)}" for k, v in value.items()) + " }"
    if isinstance(value, str):
        # A JSON string is a valid TOML basic string once DEL is escaped too.
        return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007F")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigurationError("Unsupported value in the solar file.")
    if not math.isfinite(value):
        raise ConfigurationError("Numbers must be finite.")
    if float(value).is_integer() and abs(value) < 1e12:
        return str(int(value))
    return repr(round(float(value), 4))
