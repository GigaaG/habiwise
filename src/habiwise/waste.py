"""Provider-neutral scheduled waste collection data."""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class WasteCollection:
    collection_date: date
    waste_type: str
    source: str
    provider_stream_id: str | None = None
