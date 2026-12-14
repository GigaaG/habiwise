"""Resolve Dutch addresses through the public PDOK Locatieserver free endpoint."""

import json
import re
from datetime import UTC, datetime
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import build_opener

from habiwise._provider_http import NoRedirects
from habiwise.home import Coordinates, DutchAddress, InvalidAddress, ResolvedAddress

_ENDPOINT = "https://api.pdok.nl/bzk/locatieserver/search/v3_1/free"
_FIELDS = (
    "type,bron,postcode,huisnummer,huisletter,huisnummertoevoeging,"
    "weergavenaam,straatnaam,woonplaatsnaam,gemeentenaam,provincienaam,"
    "centroide_ll,nummeraanduiding_id,adresseerbaarobject_id"
)
_ROWS = 50
_MAX_START = 10_000
_MAX_BYTES = 256 * 1024
_OPENER = build_opener(NoRedirects())


class ResolutionError(ValueError):
    """PDOK could not confirm one exact address."""


class ServiceUnavailable(ResolutionError):
    def __init__(self) -> None:
        super().__init__("PDOK Locatieserver is unavailable.")


class MalformedResponse(ResolutionError):
    def __init__(self) -> None:
        super().__init__(
            "PDOK Locatieserver returned a malformed or incomplete response."
        )


class NoMatch(ResolutionError):
    def __init__(self) -> None:
        super().__init__("PDOK Locatieserver found no exact address match.")


class AmbiguousAddress(ResolutionError):
    def __init__(self) -> None:
        super().__init__("PDOK Locatieserver found multiple exact address matches.")


def resolve_address(address: DutchAddress) -> ResolvedAddress:
    address = DutchAddress.parse(
        address.postal_code,
        address.house_number,
        address.house_letter,
        address.house_number_addition,
    )
    document = None
    total = None
    for start in range(0, _MAX_START + 1, _ROWS):
        count, docs = _search(address, start)
        if total is not None and count != total:
            raise MalformedResponse()
        total = count
        for candidate in docs:
            if _address(candidate) == address:
                if document is not None:
                    raise AmbiguousAddress()
                document = candidate
        if start + len(docs) >= count:
            break
    else:
        raise MalformedResponse()
    if document is None:
        raise NoMatch()
    return _enrich(document)


def _search(address: DutchAddress, start: int) -> tuple[int, list[dict[str, object]]]:
    # The query needs only the base address. Suffixes are checked locally.
    query = urlencode(
        {
            "q": f"postcode:{address.postal_code} AND huisnummer:{address.house_number}",
            "fq": "type:adres AND bron:BAG",
            "fl": _FIELDS,
            "sort": "id asc",
            "rows": _ROWS,
            "start": start,
        }
    )
    try:
        with _OPENER.open(f"{_ENDPOINT}?{query}", timeout=5) as response:
            body = response.read(_MAX_BYTES + 1)
    except HTTPError as error:
        error.close()
        raise ServiceUnavailable() from None
    except (OSError, HTTPException):
        raise ServiceUnavailable() from None
    if len(body) > _MAX_BYTES:
        raise MalformedResponse()
    try:
        envelope = json.loads(body)["response"]
        count = envelope["numFound"]
        docs = envelope["docs"]
        offset = envelope["start"]
        exact = envelope["numFoundExact"]
    except (ValueError, KeyError, TypeError, RecursionError):
        raise MalformedResponse() from None
    if (
        type(count) is not int
        or count < 0
        or type(offset) is not int
        or offset != start
        or exact is not True
        or not isinstance(docs, list)
        or len(docs) != min(_ROWS, max(0, count - start))
        or any(not isinstance(doc, dict) for doc in docs)
    ):
        raise MalformedResponse()
    return count, docs


def _address(doc: dict[str, object]) -> DutchAddress | None:
    if doc.get("type") != "adres" or doc.get("bron") != "BAG":
        if not isinstance(doc.get("type"), str) or not isinstance(doc.get("bron"), str):
            raise MalformedResponse()
        return None
    try:
        return DutchAddress.parse(
            doc.get("postcode"),
            doc.get("huisnummer"),
            doc.get("huisletter"),
            doc.get("huisnummertoevoeging"),
        )
    except InvalidAddress:
        raise MalformedResponse() from None


def _text(doc: dict[str, object], key: str) -> str | None:
    if key not in doc:
        return None
    value = doc[key]
    if not isinstance(value, str) or not value.strip():
        raise MalformedResponse()
    return value


def _enrich(doc: dict[str, object]) -> ResolvedAddress:
    coordinates = None
    point = _text(doc, "centroide_ll")
    if point is not None:
        match = re.fullmatch(r"POINT\s*\(\s*([^\s()]+)\s+([^\s()]+)\s*\)", point)
        if match is None:
            raise MalformedResponse()
        try:
            coordinates = Coordinates.parse(float(match[2]), float(match[1]))
        except ValueError:
            raise MalformedResponse() from None
    return ResolvedAddress(
        data_source="PDOK Locatieserver (BAG)",
        validated_at=datetime.now(UTC),
        canonical_address=_text(doc, "weergavenaam"),
        street_name=_text(doc, "straatnaam"),
        locality=_text(doc, "woonplaatsnaam"),
        municipality=_text(doc, "gemeentenaam"),
        province=_text(doc, "provincienaam"),
        coordinates=coordinates,
        bag_number_designation_id=_text(doc, "nummeraanduiding_id"),
        bag_addressable_object_id=_text(doc, "adresseerbaarobject_id"),
    )
