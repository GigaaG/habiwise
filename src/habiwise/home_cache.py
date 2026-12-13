"""Persist address resolution beside the household configuration."""

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from habiwise.home import Coordinates, DutchAddress, ResolvedAddress

_MATCHING_VERSION = 2


def _cache_path(config: Path) -> Path:
    return config.with_name(f"{config.name}.home.local.json")


def read_resolution(config: Path, address: DutchAddress) -> ResolvedAddress | None:
    try:
        with _cache_path(config).open(encoding="utf-8") as file:
            entry = json.load(file)
        if entry["address"] != asdict(address):
            return None
        # Older files may hold a case-folded match for an address with suffixes.
        if (
            address.house_letter is not None
            or address.house_number_addition is not None
        ) and entry.get("matching_version") != _MATCHING_VERSION:
            return None
        values = entry["resolution"]
        validated_at = datetime.fromisoformat(values["validated_at"])
        if validated_at.utcoffset() is None:
            return None
        fields = (
            "canonical_address",
            "street_name",
            "locality",
            "municipality",
            "province",
            "bag_number_designation_id",
            "bag_addressable_object_id",
        )
        text = {key: _optional_text(values[key]) for key in fields}
        source = _optional_text(values["data_source"])
        if source is None:
            return None
        point = values["coordinates"]
        coordinates = (
            Coordinates.parse(point["latitude"], point["longitude"])
            if point is not None
            else None
        )
        return ResolvedAddress(
            data_source=source,
            validated_at=validated_at.astimezone(UTC),
            coordinates=coordinates,
            **text,
        )
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
        return None


def _optional_text(value: object) -> str | None:
    if value is not None and (not isinstance(value, str) or not value.strip()):
        raise ValueError("Invalid cached address field.")
    return value


def save_resolution(
    config: Path, address: DutchAddress, resolution: ResolvedAddress
) -> None:
    path = _cache_path(config)
    values = asdict(resolution)
    values["validated_at"] = resolution.validated_at.isoformat()
    entry = {
        "matching_version": _MATCHING_VERSION,
        "address": asdict(address),
        "resolution": values,
    }
    temporary_path = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            suffix=".local.json",
            delete=False,
        ) as file:
            temporary_path = Path(file.name)
            json.dump(entry, file, indent=2)
            file.write("\n")
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
