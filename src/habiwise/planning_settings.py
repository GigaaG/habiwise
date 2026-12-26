"""Household settings for appliance planning, each with its origin.

The optional local `planning.local.toml` holds what the planner needs to know
about the household: the fixed electricity use (base load, cooking), the main
fuse, the feed-in rules and the appliances to plan. Every value is labelled
`standard` (a Habiwise default, an assumption) or `filled` (the household wrote
it). A later increment may add `learned`, once a meter supplies real profiles.
Nothing here is measured, and nothing is invented beyond the documented
defaults below.

Only single-phase connections are supported. Appliance power is the average per
quarter hour; phases of a programme (for example heating and spinning) are
averaged over the quarters they touch.
"""

import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import time, timedelta
from pathlib import Path

from habiwise.startup import ConfigurationError

STEP_MINUTES = 15
STANDARD = "standard"
FILLED = "filled"
MAX_APPLIANCES = 8
_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")

DEFAULT_BASE_LOAD_W = 300.0
DEFAULT_FUSE_AMPS = 25.0
DEFAULT_VOLTAGE = 230.0
DEFAULT_COOKING = (time(17, 30), time(19, 30), 2500.0)
"""Cooking window (the household's own times) and an assumed average of 2.5 kW."""
DEFAULT_FEED_IN_FIXED_EUR = 0.02
DEFAULT_FEED_IN_SHARE = 0.10
DEFAULT_FEED_IN_FEE_EUR = 0.0

# id: (minutes, watts, finish_by, enabled). Assumptions, not measurements.
_DEFAULT_APPLIANCES: dict[str, tuple[int, float, time, bool]] = {
    "dishwasher": (165, 1050.0 / 2.75, time(18, 0), True),
    "washer": (120, 700.0, time(22, 0), True),
    "dryer": (75, 2500.0, time(22, 0), False),
    "robot-vacuum": (60, 50.0, time(17, 0), False),
}
QUIET_START = time(7, 0)
"""The earliest start of a noisy appliance when the household names no start time. A
wet wash left in the drum overnight and a machine running while people sleep are
not what "it does not matter" means; a household that wants nights says so."""
NOISY_APPLIANCES = ("washer", "dryer", "robot-vacuum")
PLAN_ORDER = ("dishwasher", "washer", "dryer", "robot-vacuum")
"""The order in which known appliances are tried first; the planner also tries others."""


@dataclass(frozen=True, slots=True)
class ApplianceSpec:
    id: str
    enabled: bool
    phases: tuple[tuple[int, float], ...]
    """(minutes, average watts); minutes are whole quarter hours."""
    finish_by: time
    start_after: time | None = None
    """Earliest time of day the run may start (a quarter hour), when the household set one."""
    finish_next_day: bool = False
    """The run may end by `finish_by` of the next morning (it still starts today)."""

    @property
    def duration(self) -> timedelta:
        return timedelta(minutes=sum(minutes for minutes, _ in self.phases))

    @property
    def energy_kwh(self) -> float:
        return sum(minutes / 60 * watts for minutes, watts in self.phases) / 1000

    @property
    def profile_w(self) -> tuple[float, ...]:
        """Average watts for each consecutive quarter hour of a run."""
        profile: list[float] = []
        for minutes, watts in self.phases:
            profile.extend([watts] * (minutes // STEP_MINUTES))
        return tuple(profile)


@dataclass(frozen=True, slots=True)
class Cooking:
    start: time
    end: time
    average_w: float

    def covers(self, at: time) -> bool:
        if self.start <= self.end:
            return self.start <= at < self.end
        return at >= self.start or at < self.end


@dataclass(frozen=True, slots=True)
class FeedIn:
    """What delivering a kWh to the grid is worth: market price plus a surcharge, minus costs."""

    fixed_eur: float
    share: float
    fee_eur: float

    def value(self, market_eur: float) -> float:
        return (
            market_eur
            + self.fixed_eur
            + self.share * max(market_eur, 0.0)
            - self.fee_eur
        )


@dataclass(frozen=True, slots=True)
class PlanningSettings:
    base_load_w: float
    fuse_amps: float
    voltage: float
    cooking: Cooking | None
    feed_in: FeedIn
    appliances: tuple[ApplianceSpec, ...]
    origins: Mapping[str, str] = field(default_factory=dict)
    """Setting key to `standard` or `filled`."""

    @property
    def limit_w(self) -> float:
        """The most the connection can import at once (single phase)."""
        return self.fuse_amps * self.voltage

    def enabled(self) -> tuple[ApplianceSpec, ...]:
        return tuple(spec for spec in self.appliances if spec.enabled)

    def listing(self) -> list[dict[str, object]]:
        """The settings with their origin, for the snapshot and the explanation."""
        rows: list[dict[str, object]] = [
            self._row("base_load_w", self.base_load_w),
            self._row("main_fuse_amps", self.fuse_amps),
            self._row("mains_voltage", self.voltage),
        ]
        if self.cooking is not None:
            rows += [
                self._row("cooking.start", self.cooking.start.strftime("%H:%M")),
                self._row("cooking.end", self.cooking.end.strftime("%H:%M")),
                self._row("cooking.average_w", self.cooking.average_w),
            ]
        rows += [
            self._row("feed_in.surcharge_eur_per_kwh", self.feed_in.fixed_eur),
            self._row("feed_in.surcharge_share", self.feed_in.share),
            self._row("feed_in.fee_eur_per_kwh", self.feed_in.fee_eur),
        ]
        for spec in self.enabled():
            rows += [
                self._row(
                    f"appliances.{spec.id}.energy_kwh", round(spec.energy_kwh, 3)
                ),
                self._row(
                    f"appliances.{spec.id}.duration_minutes",
                    int(spec.duration.total_seconds() // 60),
                ),
                self._row(
                    f"appliances.{spec.id}.finish_by", spec.finish_by.strftime("%H:%M")
                ),
            ]
            if spec.finish_next_day:
                rows.append(self._row(f"appliances.{spec.id}.finish_next_day", True))
            if spec.start_after is not None:
                rows.append(
                    self._row(
                        f"appliances.{spec.id}.start_after",
                        spec.start_after.strftime("%H:%M"),
                    )
                )
        return rows

    def _row(self, key: str, value: object) -> dict[str, object]:
        origin = self.origins.get(key)
        if origin is None and key.startswith("appliances."):
            # Energy and duration are derived from whichever keys the file set.
            origin = self.origins.get(key.rsplit(".", 1)[0], STANDARD)
        return {"key": key, "value": value, "origin": origin or STANDARD}


def default_settings() -> PlanningSettings:
    """The documented defaults: every value is a labelled assumption."""
    return parse_settings({})


def load_settings(path: Path) -> PlanningSettings:
    """Read and validate a local planning settings file."""
    try:
        with path.open("rb") as file:
            table = tomllib.load(file)
    except OSError:
        raise ConfigurationError(
            "Cannot read the planning settings file. Check its path and permissions."
        ) from None
    except UnicodeDecodeError:
        raise ConfigurationError("The planning settings must be UTF-8 TOML.") from None
    except (tomllib.TOMLDecodeError, ValueError):
        raise ConfigurationError("Invalid planning settings TOML.") from None
    return parse_settings(table)


def parse_settings(table: Mapping[str, object]) -> PlanningSettings:
    _only(table, "the planning file", {"household", "cooking", "feed_in", "appliances"})
    origins: dict[str, str] = {}
    household = _table(table.get("household", {}), "household")
    _only(household, "household", {"base_load_w", "main_fuse_amps", "mains_voltage"})
    base = _number(household, "base_load_w", DEFAULT_BASE_LOAD_W, 0, 5000, origins)
    fuse = _number(household, "main_fuse_amps", DEFAULT_FUSE_AMPS, 6, 80, origins)
    voltage = _number(household, "mains_voltage", DEFAULT_VOLTAGE, 100, 260, origins)
    for key in ("base_load_w", "main_fuse_amps", "mains_voltage"):
        if key in household:
            origins[key] = FILLED

    cooking = _cooking(table.get("cooking"), origins)
    feed = _table(table.get("feed_in", {}), "feed_in")
    _only(
        feed,
        "feed_in",
        {"surcharge_eur_per_kwh", "surcharge_share", "fee_eur_per_kwh"},
    )
    feed_in = FeedIn(
        _number(
            feed, "surcharge_eur_per_kwh", DEFAULT_FEED_IN_FIXED_EUR, -1, 1, origins
        ),
        _number(feed, "surcharge_share", DEFAULT_FEED_IN_SHARE, 0, 1, origins),
        _number(feed, "fee_eur_per_kwh", DEFAULT_FEED_IN_FEE_EUR, 0, 1, origins),
    )
    for key in ("surcharge_eur_per_kwh", "surcharge_share", "fee_eur_per_kwh"):
        if key in feed:
            origins[f"feed_in.{key}"] = FILLED
    appliances = _appliances(table.get("appliances", {}), origins)
    return PlanningSettings(base, fuse, voltage, cooking, feed_in, appliances, origins)


def _cooking(value: object, origins: dict[str, str]) -> Cooking | None:
    start, end, watts = DEFAULT_COOKING
    if value is None:
        return Cooking(start, end, watts)
    table = _table(value, "cooking")
    _only(table, "cooking", {"enabled", "start", "end", "average_w"})
    enabled = table.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ConfigurationError("cooking.enabled must be true or false.")
    if not enabled:
        return None
    for key in ("start", "end", "average_w"):
        if key in table:
            origins[f"cooking.{key}"] = FILLED
    start = _clock(table.get("start", start.strftime("%H:%M")), "cooking.start")
    end = _clock(table.get("end", end.strftime("%H:%M")), "cooking.end")
    average = _number(table, "average_w", watts, 0, 11000, {})
    if start == end:
        raise ConfigurationError("cooking.start and cooking.end must differ.")
    return Cooking(start, end, average)


def _appliances(value: object, origins: dict[str, str]) -> tuple[ApplianceSpec, ...]:
    table = _table(value, "appliances")
    if len(table) > MAX_APPLIANCES:
        raise ConfigurationError(f"At most {MAX_APPLIANCES} appliances are supported.")
    for name in table:
        if name not in _DEFAULT_APPLIANCES:
            raise ConfigurationError(
                f"Unknown appliance {name}; known: {', '.join(_DEFAULT_APPLIANCES)}."
            )
    specs: list[ApplianceSpec] = []
    for name in _DEFAULT_APPLIANCES:
        entry = _table(table.get(name, {}), f"appliances.{name}")
        specs.append(_appliance(name, entry, origins, name in table))
    return tuple(specs)


def _appliance(
    name: str, entry: Mapping[str, object], origins: dict[str, str], listed: bool
) -> ApplianceSpec:
    _only(
        entry,
        f"appliances.{name}",
        {
            "enabled",
            "duration_minutes",
            "power_w",
            "energy_kwh",
            "phases",
            "finish_by",
            "start_after",
            "finish_next_day",
        },
    )
    minutes0, watts0, finish0, enabled0 = _DEFAULT_APPLIANCES[name]
    # Listing an appliance in the file turns it on unless it says otherwise.
    enabled = entry.get("enabled", True if listed else enabled0)
    if not isinstance(enabled, bool):
        raise ConfigurationError(f"appliances.{name}.enabled must be true or false.")
    if sum(key in entry for key in ("power_w", "energy_kwh", "phases")) > 1:
        raise ConfigurationError(
            f"appliances.{name}: use only one of power_w, energy_kwh or phases."
        )
    if "phases" in entry:
        phases = _phases(entry["phases"], name)
    else:
        minutes = _minutes(entry.get("duration_minutes", minutes0), name)
        if "energy_kwh" in entry:
            energy = _number(entry, "energy_kwh", 0.0, 0.001, 50, {})
            watts = energy * 1000 / (minutes / 60)
        else:
            watts = _number(entry, "power_w", watts0, 1, 11000, {})
        if minutes == 0 or watts == 0:
            raise ConfigurationError(
                f"appliances.{name} needs a duration and a power or energy."
            )
        phases = ((minutes, watts),)
    finish = (
        _clock(entry["finish_by"], f"appliances.{name}.finish_by")
        if "finish_by" in entry
        else finish0
    )
    start_after = None
    if "start_after" in entry:
        start_after = _clock(entry["start_after"], f"appliances.{name}.start_after")
        if start_after.minute % STEP_MINUTES:
            raise ConfigurationError(
                f"appliances.{name}.start_after must be a whole quarter hour."
            )
    next_day = entry.get("finish_next_day", False)
    if not isinstance(next_day, bool):
        raise ConfigurationError(
            f"appliances.{name}.finish_next_day must be true or false."
        )
    if listed:
        origins[f"appliances.{name}"] = FILLED if entry else STANDARD
    return ApplianceSpec(name, enabled, phases, finish, start_after, next_day)


def _phases(value: object, name: str) -> tuple[tuple[int, float], ...]:
    if not isinstance(value, list) or not value or len(value) > 24:
        raise ConfigurationError(f"appliances.{name}.phases needs 1 to 24 entries.")
    phases: list[tuple[int, float]] = []
    for entry in value:
        table = _table(entry, f"appliances.{name}.phases")
        _only(table, f"appliances.{name}.phases", {"minutes", "watts"})
        minutes = _minutes(table.get("minutes"), name)
        watts = _number(table, "watts", -1.0, 0, 11000, {})
        if watts < 0:
            raise ConfigurationError(f"appliances.{name}.phases needs watts.")
        phases.append((minutes, watts))
    return tuple(phases)


def _minutes(value: object, name: str) -> int:
    if type(value) is not int or not (
        STEP_MINUTES <= value <= 24 * 60 and value % STEP_MINUTES == 0
    ):
        raise ConfigurationError(
            f"appliances.{name}: minutes are whole quarter hours up to 24 hours."
        )
    return value


def _clock(value: object, label: str) -> time:
    if not isinstance(value, str) or not _TIME.fullmatch(value):
        raise ConfigurationError(f"{label} must be a time such as 22:00.")
    return time(int(value[:2]), int(value[3:]))


def _number(
    table: Mapping[str, object],
    key: str,
    default: float,
    low: float,
    high: float,
    origins: dict[str, str],
) -> float:
    value = table.get(key, default)
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not low <= float(value) <= high
    ):
        raise ConfigurationError(f"{key} must be a number from {low:g} to {high:g}.")
    return float(value)


def _table(value: object, label: str) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise ConfigurationError(f"{label} must be a table.")
    return value


def _only(table: Mapping[str, object], label: str, allowed: set[str]) -> None:
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise ConfigurationError(f"Unknown key in {label}: {unknown[0]}.")
