"""The shared local Zonneplan snapshot: selection, cache and fair-use policy.

One private JSON file holds the selected household's connection identifiers and
the last successful snapshot of each section. Reading it makes no network
request. `refresh` fetches only the sections it is asked for, and only when the
cache is older than Habiwise's conservative minimum interval for that section.
These intervals are Habiwise defaults, not provider-approved limits. There is no
retry: a failure, rate limit or rejected login stops the run and keeps the last
snapshot.
"""

import json
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from enum import Enum
from pathlib import Path

from habiwise import local_credentials
from habiwise.energy import (
    Commodity,
    EnergyReading,
    Quantity,
    SustainabilityInterval,
    TariffInterval,
    Unit,
)
from habiwise.zonneplan_api import (
    ELECTRICITY,
    ELECTRICITY_PRICES,
    GAS,
    GAS_PRICES,
    PROVIDER_TIMEZONE,
    SUMMARY,
    Household,
    PriceChart,
    RateLimited,
    ZonneplanClient,
    ZonneplanError,
    parse_electricity,
    parse_electricity_prices,
    parse_gas,
    parse_gas_prices,
    parse_summary,
    valid_identifier,
)

STATE_FILE_ENV = "HABIWISE_ZONNEPLAN_STATE"
DEFAULT_STATE_FILE = "zonneplan.local.json"
FORMAT = 1

SECTIONS = ("summary", "electricity", "gas", "electricity_tariffs", "gas_tariff")
MIN_INTERVAL = {
    "summary": timedelta(minutes=5),
    "electricity": timedelta(minutes=15),
    "gas": timedelta(minutes=60),
}
TARIFF_MIN_GAP = timedelta(minutes=15)  # between fetches that find nothing current
TOMORROW_RETRY = timedelta(hours=1)  # between searches for tomorrow's prices
TOMORROW_FROM_HOUR = 13  # local; day-ahead prices are published around this time
DEFAULT_COOLDOWN = timedelta(minutes=15)  # without a usable Retry-After
_CLOCK_TOLERANCE = timedelta(minutes=5)


class StateError(ValueError):
    """The cache file is unreadable or from an incompatible version."""


class NotSelected(ValueError):
    """No household is selected yet."""


class ClockError(ValueError):
    """The clock is earlier than the cache it would be compared with."""


class CoolingDown(ZonneplanError):
    """Zonneplan asked Habiwise to wait; no request is made until then."""

    def __init__(self, until: datetime) -> None:
        stamp = until.astimezone(PROVIDER_TIMEZONE).isoformat(timespec="minutes")
        super().__init__(
            f"Zonneplan asked Habiwise to wait. No request was made; try after {stamp}."
        )


@dataclass(frozen=True, slots=True)
class Selection:
    """Private identifiers of the selected household; not part of any output."""

    address_group: str
    electricity_connection: str | None
    p1_connection: str | None
    gas_connection: str | None
    p1_has_gas: bool

    def __post_init__(self) -> None:
        for value in (
            self.address_group,
            self.electricity_connection,
            self.p1_connection,
            self.gas_connection,
        ):
            if value is not None and not valid_identifier(value):
                raise ValueError("A selected identifier is not a plain identifier")

    @classmethod
    def of(cls, household: Household) -> "Selection":
        return cls(
            household.address_group,
            household.electricity_connection,
            household.p1_connection,
            household.gas_connection,
            household.p1_has_gas,
        )


@dataclass(frozen=True, slots=True)
class Section:
    """The last successful snapshot of one section. Empty means none was offered."""

    fetched_at: datetime
    readings: tuple[EnergyReading, ...] = ()
    tariffs: tuple[TariffInterval, ...] = ()
    sustainability: tuple[SustainabilityInterval, ...] = ()


@dataclass(slots=True)
class State:
    selection: Selection | None = None
    sections: dict[str, Section] = field(default_factory=dict)
    blocked_until: datetime | None = None

    def select(self, household: Household) -> None:
        selection = Selection.of(household)
        if selection != self.selection:
            self.sections.clear()
        self.selection = selection


# -- file ---------------------------------------------------------------------


def state_file_path() -> Path:
    return Path(os.environ.get(STATE_FILE_ENV) or DEFAULT_STATE_FILE)


def _dump(value: object) -> object:
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _dump(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, tuple | list):
        return [_dump(item) for item in value]
    if isinstance(value, dict):
        return {key: _dump(item) for key, item in value.items()}
    return value


def _when(value: object) -> datetime | None:
    return None if value is None else datetime.fromisoformat(str(value))


def _reading(item: dict[str, object]) -> EnergyReading:
    return EnergyReading(
        Quantity(item["quantity"]),
        Decimal(str(item["value"])),
        Unit(item["unit"]),
        _when(item["measured_at"]),
        _when(item["period_start"]),
        _when(item["period_end"]),
        None if item["tax_included"] is None else bool(item["tax_included"]),
    )


def _optional_price(value: object) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _tariff(item: dict[str, object]) -> TariffInterval:
    return TariffInterval(
        Commodity(item["commodity"]),
        datetime.fromisoformat(str(item["start"])),
        datetime.fromisoformat(str(item["end"])),
        str(item["currency"]),
        Unit(item["unit"]),
        _optional_price(item["price_including_tax"]),
        _optional_price(item["price_excluding_tax"]),
    )


def _score(item: dict[str, object]) -> SustainabilityInterval:
    return SustainabilityInterval(
        datetime.fromisoformat(str(item["start"])),
        datetime.fromisoformat(str(item["end"])),
        Decimal(str(item["value"])),
        str(item["unit"]),
        str(item["source"]),
    )


def _items(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list) or not all(isinstance(i, dict) for i in value):
        raise TypeError
    return value


def _decode(document: object) -> State:
    if not isinstance(document, dict) or document.get("format") != FORMAT:
        raise TypeError
    selection = document["selection"]
    state = State(
        None if selection is None else Selection(**selection),
        blocked_until=_when(document["blocked_until"]),
    )
    for name, item in document["sections"].items():
        if name not in SECTIONS:
            raise ValueError
        fetched_at = _when(item["fetched_at"])
        if fetched_at is None or fetched_at.utcoffset() is None:
            raise ValueError
        state.sections[name] = Section(
            fetched_at.astimezone(UTC),
            tuple(_reading(i) for i in _items(item["readings"])),
            tuple(_tariff(i) for i in _items(item["tariffs"])),
            tuple(_score(i) for i in _items(item["sustainability"])),
        )
    return state


class StateFile:
    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> State:
        """Read the cache. A missing file is an empty state; a bad one is left intact."""
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return State()
        except (OSError, UnicodeDecodeError):
            raise StateError("The Zonneplan cache file cannot be read.") from None
        try:
            return _decode(json.loads(text))
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            InvalidOperation,
            RecursionError,
        ):
            raise StateError(
                "The Zonneplan cache file is invalid or from an incompatible version. "
                "It was left unchanged; set another path or remove it."
            ) from None

    def save(self, state: State) -> None:
        document = {
            "format": FORMAT,
            **{
                f: _dump(getattr(state, f))
                for f in ("selection", "sections", "blocked_until")
            },
        }
        local_credentials.write_private_text(
            self._path, json.dumps(document, indent=2) + "\n"
        )


# -- fair-use policy ----------------------------------------------------------


def is_due(
    name: str, section: Section | None, now: datetime, *, honor_gap: bool = True
) -> bool:
    """Whether a refresh of this section is warranted now.

    `honor_gap=False` ignores the minimum gap between fetches that found
    nothing current, to tell a stale snapshot from a merely recent one.
    """
    if section is None:
        return True
    if section.fetched_at - now > _CLOCK_TOLERANCE:
        raise ClockError(
            "The system clock is earlier than the cached Zonneplan snapshot. "
            "Correct the clock before refreshing."
        )
    age = now - section.fetched_at
    if name in MIN_INTERVAL:
        return age >= MIN_INTERVAL[name]
    gap_elapsed = age >= TARIFF_MIN_GAP or not honor_gap
    if not any(tariff.covers(now) for tariff in section.tariffs):
        return gap_elapsed  # nothing current: the interval has expired
    if name == "gas_tariff":
        return False  # valid until the current interval expires
    local = now.astimezone(PROVIDER_TIMEZONE)
    end_of_tomorrow = datetime.combine(
        local.date() + timedelta(days=2), time.min, PROVIDER_TIMEZONE
    )
    if max(tariff.end for tariff in section.tariffs) >= end_of_tomorrow:
        return False  # the published horizon already includes tomorrow
    return local.hour >= TOMORROW_FROM_HOUR and (age >= TOMORROW_RETRY or not honor_gap)


# -- refresh ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Outcome:
    section: str
    status: str  # fetched | fresh | not configured
    detail: str = ""


@dataclass(frozen=True, slots=True)
class RefreshResult:
    outcomes: tuple[Outcome, ...]
    error: Exception | None = None


def _readings(
    parse: Callable[[object], tuple[EnergyReading, ...]],
) -> Callable[[object, datetime], Section]:
    return lambda data, now: Section(now, readings=parse(data))


def _chart(
    parse: Callable[[object], PriceChart],
) -> Callable[[object, datetime], Section]:
    def build(data: object, now: datetime) -> Section:
        chart = parse(data)
        return Section(now, tariffs=chart.tariffs, sustainability=chart.sustainability)

    return build


# name -> (endpoint, connection used, parser)
_FETCH: dict[str, tuple[str, str, Callable[[object, datetime], Section]]] = {
    "summary": (SUMMARY, "electricity_connection", _readings(parse_summary)),
    "electricity": (ELECTRICITY, "p1_connection", _readings(parse_electricity)),
    "gas": (GAS, "p1_connection", _readings(parse_gas)),
    "electricity_tariffs": (
        ELECTRICITY_PRICES,
        "electricity_connection",
        _chart(parse_electricity_prices),
    ),
    "gas_tariff": (GAS_PRICES, "gas_connection", _chart(parse_gas_prices)),
}


def _connection(selection: Selection, name: str) -> str | None:
    if name == "gas" and not selection.p1_has_gas:
        return None
    return getattr(selection, _FETCH[name][1])  # type: ignore[no-any-return]


def _cooldown(error: RateLimited, now: datetime) -> datetime:
    """When requests may resume: the provider's Retry-After in full, else a default.

    A missing, malformed, zero or past Retry-After is not a usable instruction,
    so it gets the conservative default instead of no pause at all.
    """
    wait = error.retry_delay
    try:
        until = now + wait if isinstance(wait, timedelta) else wait
    except OverflowError:
        until = None
    return until if until is not None and until > now else now + DEFAULT_COOLDOWN


def check_cooldown(file: StateFile, now: datetime) -> None:
    """Refuse before any network use while Zonneplan has asked for a pause."""
    until = file.load().blocked_until
    if until is not None and now < until:
        raise CoolingDown(until)


def record_rate_limit(file: StateFile, error: RateLimited, now: datetime) -> None:
    """Persist the pause that an HTTP 429 asked for, whichever command met it."""
    state = file.load()
    state.blocked_until = _cooldown(error, now)
    file.save(state)


def refresh(
    client: ZonneplanClient,
    file: StateFile,
    names: Sequence[str],
    now: datetime,
) -> RefreshResult:
    """Fetch the named sections that are due, saving after each, and stop at a failure."""
    state = file.load()
    if state.selection is None:
        raise NotSelected(
            "No Zonneplan household is selected. Run: python -m habiwise.zonneplan login"
        )
    if state.blocked_until is not None and now < state.blocked_until:
        return RefreshResult((), CoolingDown(state.blocked_until))
    outcomes: list[Outcome] = []
    for name in names:
        connection = _connection(state.selection, name)
        if connection is None:
            outcomes.append(Outcome(name, "not configured"))
            continue
        if not is_due(name, state.sections.get(name), now):
            outcomes.append(Outcome(name, "fresh"))
            continue
        path, _, build = _FETCH[name]
        try:
            section = build(client.get(path.format(connection)), now)
        except RateLimited as error:
            state.blocked_until = _cooldown(error, now)
            file.save(state)
            return RefreshResult(tuple(outcomes), error)
        except ZonneplanError as error:
            return RefreshResult(tuple(outcomes), error)
        state.sections[name] = section
        state.blocked_until = None
        file.save(state)
        outcomes.append(Outcome(name, "fetched"))
    return RefreshResult(tuple(outcomes))
