"""Provider-neutral scheduled waste collection data."""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class WasteCollection:
    collection_date: date
    waste_type: str
    source: str
    provider_stream_id: str | None = None


@dataclass(frozen=True)
class WasteSchedule:
    """Upcoming collections and how far the provider's calendar is known to reach."""

    collections: tuple[WasteCollection, ...]
    covered_until: date
    """The last day for which the provider published a calendar. Later days are
    unknown, not empty."""


KINDS = ("gft", "rest", "paper", "packaging", "textile", "other")
_KIND_WORDS = (
    ("gft", ("gft", "groente", "organisch", "etensrest")),
    ("rest", ("restafval", "rest afval")),
    ("paper", ("papier", "karton")),
    ("packaging", ("plastic", "pmd", "verpakking", "drinkpak", "blik")),
    ("textile", ("textiel",)),
)
_SHORT_NAMES = {
    "gft": "GFT",
    "rest": "restafval",
    "paper": "papier",
    "packaging": "plastic en blik",
    "textile": "textiel",
}


def classify(title: str) -> str:
    """The kind of a provider's stream title, or `other` when it is not recognised."""
    lowered = title.casefold()
    if lowered.strip() == "rest":
        return "rest"
    for kind, words in _KIND_WORDS:
        if any(word in lowered for word in words):
            return kind
    return "other"


def short_name(kind: str, title: str) -> str:
    """A name short enough for a card title: ours for common kinds, else the provider's
    own, cut at its first comma ("Kerstbomen" stays "kerstbomen")."""
    if kind in _SHORT_NAMES:
        return _SHORT_NAMES[kind]
    first = title.split(",")[0].strip()
    return first if first[:2].isupper() else first[:1].lower() + first[1:]
