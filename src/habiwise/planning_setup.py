"""Turn a reviewed appliance wizard draft into the planning file the planner reads.

A draft says which appliances the household has, when they must be done and what
it knows about the home. Values left as `null` ("I don't know") are not written,
so they stay labelled `standard`. The result is validated by `parse_settings`, so
the wizard cannot write anything the planner would reject. Keys the wizard does
not ask about (base load, feed-in terms, power profiles) are kept as they were.

`preview` plans the household's appliances on an invented day. It is an
illustration of how the plan works and contains no measured or forecast data.
"""

import hashlib
import json
import math
import tomllib
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path

from habiwise.local_credentials import write_private_text
from habiwise.planning_settings import (
    PLAN_ORDER,
    ApplianceSpec,
    PlanningSettings,
    load_settings,
    parse_settings,
)
from habiwise.startup import ConfigurationError

APPLIANCES = PLAN_ORDER
"""Appliances the planner knows, in the order the wizard offers them."""
type Habit = tuple[str | None, str, bool]
"""(start_after, finish_by, finish_next_day) that a daily habit stands for."""
HABITS: dict[str, dict[str, Habit]] = {
    "dishwasher": {
        "day": ("09:00", "17:00", False),
        "night": ("21:00", "07:00", True),
        "any": (None, "07:00", True),
    },
    "washer": {
        "day": ("09:00", "17:00", False),
        "evening": ("17:00", "22:00", False),
        "any": (None, "22:00", False),
    },
    "dryer": {
        "day": ("09:00", "17:00", False),
        "evening": ("17:00", "22:00", False),
        "any": (None, "22:00", False),
    },
    "robot-vacuum": {
        "day": ("09:00", "17:00", False),
        "any": (None, "17:00", False),
    },
}
"""Plain-language habits per appliance; the wizard asks for a habit first and the
precise times are optional. Nothing else is stored: a habit is only recognised
again by its times, and other times are shown as the household's own."""
_PROFILE_KEYS = ("energy_kwh", "power_w", "phases", "duration_minutes")


class Conflict(ConfigurationError):
    """The file changed since the wizard loaded it."""


def fingerprint(path: Path) -> str | None:
    """A digest of the file as it is now, or None when there is no file."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    except FileNotFoundError:
        return None


def draft_of(path: Path) -> dict[str, object]:
    """What the wizard shows: the saved choices, or the documented defaults."""
    first_time = not path.exists()
    settings = parse_settings({}) if first_time else load_settings(path)
    rows = {str(row["key"]): row for row in settings.listing()}

    raw = {} if first_time else (load_raw(path) or {})
    raw_appliances = raw.get("appliances", {})

    def set_in_file(name: str, *keys: str) -> bool:
        entry = raw_appliances.get(name, {}) if isinstance(raw_appliances, dict) else {}
        return isinstance(entry, dict) and any(key in entry for key in keys)

    def filled(key: str) -> object:
        row = rows.get(key)
        return row["value"] if row and row["origin"] == "filled" else None

    appliances: dict[str, object] = {}
    for spec in settings.appliances:
        prefix = f"appliances.{spec.id}"
        listed = f"appliances.{spec.id}" in settings.origins
        start, finish, next_day = HABITS[spec.id]["any"]
        if not listed:
            # Not in the file yet: it starts at "does not matter".
            times = (start, finish, next_day)
            habit = "any"
        else:
            times = (
                None
                if spec.start_after is None
                else spec.start_after.strftime("%H:%M"),
                spec.finish_by.strftime("%H:%M"),
                spec.finish_next_day,
            )
            habit = _habit_of(spec)
        appliances[spec.id] = {
            # Without a file nothing is ticked: the household chooses.
            "enabled": spec.enabled and not first_time,
            "start_after": times[0],
            "finish_by": times[1],
            "finish_next_day": times[2],
            "habit": habit,
            # Only what the household wrote: a derived value is still an estimate.
            "energy_kwh": filled(f"{prefix}.energy_kwh")
            if set_in_file(spec.id, "energy_kwh", "power_w", "phases")
            else None,
            "duration_minutes": filled(f"{prefix}.duration_minutes")
            if set_in_file(spec.id, "duration_minutes", "phases")
            else None,
            "default_energy_kwh": round(spec.energy_kwh, 2),
            "default_duration_minutes": int(spec.duration.total_seconds() // 60),
        }
    cooking = settings.cooking
    return {
        "habits": {
            name: {habit: list(times) for habit, times in options.items()}
            for name, options in HABITS.items()
        },
        "fuse_amps": filled("main_fuse_amps"),
        "default_fuse_amps": settings.fuse_amps,
        "cooking": None
        if cooking is None
        else {
            "start": cooking.start.strftime("%H:%M"),
            "end": cooking.end.strftime("%H:%M"),
        },
        "appliances": appliances,
    }


def _habit_of(spec: ApplianceSpec) -> str:
    start = None if spec.start_after is None else spec.start_after.strftime("%H:%M")
    here = (start, spec.finish_by.strftime("%H:%M"), spec.finish_next_day)
    for name, habit in HABITS[spec.id].items():
        if habit == here:
            return name
    return "custom"


def build_table(
    draft: Mapping[str, object], existing: Mapping[str, object] | None
) -> dict[str, object]:
    """The planning table: the draft's choices over what the file already holds."""
    table = deepcopy(dict(existing or {}))
    household = _section(table, "household")
    fuse = draft.get("fuse_amps")
    if fuse is None:
        household.pop("main_fuse_amps", None)
    else:
        household["main_fuse_amps"] = _number(fuse)
    if household:
        table["household"] = household
    else:
        table.pop("household", None)

    cooking = draft.get("cooking")
    entry = _section(table, "cooking")
    if cooking is None:
        table["cooking"] = {"enabled": False}
    else:
        if not isinstance(cooking, Mapping):
            raise ValueError
        entry.pop("enabled", None)
        for key in ("start", "end"):
            if key in entry or str(cooking[key]) != _default_cooking()[key]:
                entry[key] = str(cooking[key])
        if entry:
            table["cooking"] = entry
        else:
            table.pop("cooking", None)

    chosen = draft.get("appliances")
    if not isinstance(chosen, Mapping):
        raise ValueError
    appliances = _section(table, "appliances")
    for name in APPLIANCES:
        values = chosen.get(name)
        if not isinstance(values, Mapping) or values.get("enabled") is not True:
            appliances[name] = {"enabled": False}
            continue
        item = _section(appliances, name)
        item.pop("enabled", None)
        next_day = values.get("finish_next_day") is True
        for key in ("finish_by", "start_after"):
            value = values.get(key)
            if (
                key == "finish_by"
                and key not in item
                and not next_day
                and value == _default(name)
            ):
                value = None  # untouched: it stays a labelled assumption
            _set(item, key, value)
        if next_day:
            item["finish_next_day"] = True
        else:
            item.pop("finish_next_day", None)
        profile = {key: values.get(key) for key in ("energy_kwh", "duration_minutes")}
        if any(value is not None for value in profile.values()):
            # A new estimate replaces an older power profile instead of mixing.
            for key in _PROFILE_KEYS:
                item.pop(key, None)
            for key, value in profile.items():
                _set(item, key, value)
        appliances[name] = item
    table["appliances"] = appliances
    return table


def _default(name: str) -> str:
    spec = next(s for s in parse_settings({}).appliances if s.id == name)
    return spec.finish_by.strftime("%H:%M")


def _default_cooking() -> dict[str, str]:
    cooking = parse_settings({}).cooking
    assert cooking is not None
    return {
        "start": cooking.start.strftime("%H:%M"),
        "end": cooking.end.strftime("%H:%M"),
    }


def validate(
    draft: Mapping[str, object], existing: Mapping[str, object] | None
) -> PlanningSettings:
    settings = parse_settings(build_table(draft, existing))
    if not settings.enabled():
        raise ConfigurationError("Choose at least one appliance.")
    return settings


def load_raw(path: Path) -> dict[str, object] | None:
    if not path.exists():
        return None
    load_settings(path)  # reject an invalid file before it is used as a base
    with path.open("rb") as file:
        return tomllib.load(file)


def save(path: Path, draft: Mapping[str, object], base: str | None) -> str:
    """Write the reviewed draft; `base` is the fingerprint it was edited from.

    The previous file is kept beside the new one as `<name>.previous.local.toml`.
    """
    if fingerprint(path) != base:
        raise Conflict("The planning file changed since the wizard loaded it.")
    existing = load_raw(path)
    table = build_table(draft, existing)
    parse_settings(table)
    text = to_toml(table)
    if existing is not None:
        write_private_text(
            path.with_name(
                path.name.removesuffix(".toml").removesuffix(".local")
                + ".previous.local.toml"
            ),
            path.read_text(encoding="utf-8"),
        )
    write_private_text(path, text)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def to_toml(table: Mapping[str, object]) -> str:
    lines = [
        "# Written by the Habiwise appliance wizard. See docs/appliance-wizard.md."
    ]
    for name, value in table.items():
        if not isinstance(value, dict):
            raise ConfigurationError("Unsupported value in the planning file.")
        scalars = {k: v for k, v in value.items() if not isinstance(v, dict | list)}
        lines += ["", f"[{name}]", *(f"{k} = {_toml(v)}" for k, v in scalars.items())]
        for key, sub in value.items():
            if isinstance(sub, dict):
                lines += ["", f"[{name}.{_key(key)}]"]
                for k, v in sub.items():
                    if not isinstance(v, list):
                        lines.append(f"{k} = {_toml(v)}")
                for k, v in sub.items():
                    if isinstance(v, list):
                        for phase in v:
                            lines += ["", f"[[{name}.{_key(key)}.{k}]]"]
                            lines += [f"{a} = {_toml(b)}" for a, b in phase.items()]
    return "\n".join(lines) + "\n"


def _section(table: dict[str, object], name: str) -> dict[str, object]:
    value = table.get(name, {})
    if not isinstance(value, dict):
        raise ConfigurationError(f"{name} must be a table.")
    return value


def _set(item: dict[str, object], key: str, value: object) -> None:
    if value is None:
        item.pop(key, None)
    elif key in ("finish_by", "start_after"):
        item[key] = str(value)
    else:
        item[key] = _number(value)


def _number(value: object) -> float | int:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError
    if not math.isfinite(value):
        raise ValueError
    return value


def _key(name: str) -> str:
    return (
        name if name.replace("-", "").replace("_", "").isalnum() else json.dumps(name)
    )


def _toml(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007F")
    if isinstance(value, int | float) and math.isfinite(value):
        if float(value).is_integer() and abs(value) < 1e12:
            return str(int(value))
        return repr(round(float(value), 4))
    raise ConfigurationError("Unsupported value in the planning file.")
