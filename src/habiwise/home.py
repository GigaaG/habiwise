"""Shared home profile and address values."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo


class InvalidAddress(ValueError):
    """The supplied address fields cannot be used."""


@dataclass(frozen=True)
class DutchAddress:
    postal_code: str
    house_number: int
    house_letter: str | None = None
    house_number_addition: str | None = None

    @classmethod
    def parse(
        cls,
        postal_code: object,
        house_number: object,
        house_letter: object = None,
        house_number_addition: object = None,
    ) -> DutchAddress:
        if not isinstance(postal_code, str) or not re.fullmatch(
            r"[1-9][0-9]{3}\s*[A-Za-z]{2}", postal_code.strip()
        ):
            raise InvalidAddress("home.address.postal_code must be a Dutch postcode.")
        if type(house_number) is not int or house_number < 1:
            raise InvalidAddress(
                "home.address.house_number must be a positive integer."
            )
        if house_letter is not None:
            if not isinstance(house_letter, str) or not re.fullmatch(
                r"[A-Za-z]", house_letter.strip()
            ):
                raise InvalidAddress("home.address.house_letter must be one letter.")
            house_letter = house_letter.strip().upper()
        if house_number_addition is not None:
            if (
                not isinstance(house_number_addition, str)
                or not house_number_addition.strip()
            ):
                raise InvalidAddress(
                    "home.address.house_number_addition must be a nonempty string."
                )
            house_number_addition = house_number_addition.strip().upper()
        return cls(
            "".join(postal_code.split()).upper(),
            house_number,
            house_letter,
            house_number_addition,
        )


@dataclass(frozen=True)
class InternationalAddress:
    address_line: str | None = None
    postal_code: str | None = None
    locality: str | None = None
    region: str | None = None


@dataclass(frozen=True)
class Coordinates:
    latitude: float
    longitude: float

    @classmethod
    def parse(cls, latitude: object, longitude: object) -> Coordinates:
        return cls(
            _coordinate(latitude, 90, "latitude"),
            _coordinate(longitude, 180, "longitude"),
        )


def _coordinate(value: object, limit: int, field: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not (-limit <= value <= limit)
    ):
        raise ValueError(
            f"{field} must be a finite number between {-limit} and {limit}."
        )
    return float(value)


@dataclass(frozen=True)
class ResolvedAddress:
    data_source: str
    validated_at: datetime
    canonical_address: str | None = None
    street_name: str | None = None
    locality: str | None = None
    municipality: str | None = None
    province: str | None = None
    coordinates: Coordinates | None = None
    bag_number_designation_id: str | None = None
    bag_addressable_object_id: str | None = None


@dataclass(frozen=True)
class HomeProfile:
    country_code: str
    timezone: ZoneInfo
    address: DutchAddress | InternationalAddress | None = None
    manual_coordinates: Coordinates | None = None
    resolution: ResolvedAddress | None = None

    @property
    def coordinates(self) -> Coordinates | None:
        if self.manual_coordinates is not None:
            return self.manual_coordinates
        return self.resolution.coordinates if self.resolution is not None else None

    @property
    def coordinate_source(self) -> Literal["manual", "resolved"] | None:
        if self.manual_coordinates is not None:
            return "manual"
        return "resolved" if self.coordinates is not None else None
