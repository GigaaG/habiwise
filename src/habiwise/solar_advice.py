"""How much modelled solar production could help an appliance run.

Only the `solarProduction` snapshot block is read (itself built from stored
weather); nothing here makes a request. The block holds *gross* modelled
production. It is not free surplus: the household keeps using electricity, and
no meter or inverter reports how much. The documented assumption is a constant
base load that the sun serves first; only what exceeds it counts as possible
surplus, and a run claims surplus that an earlier-planned overlapping run has
not already used. Export and import tariffs are unknown, so the result is a
coarse qualitative level, never a saving, a percentage or a guarantee.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

ASSUMED_BASE_LOAD_W = 300.0
"""Documented assumption: electricity the household uses regardless of the appliance."""
BASIS = "modelled-gross-minus-assumed-base-load"
HIGH_SHARE = 2 / 3
PARTIAL_SHARE = 1 / 3
STEP = timedelta(minutes=15)
SLICE = timedelta(minutes=10)

type Level = Literal["high", "partial", "none"]
RANK: dict[Level, int] = {"none": 0, "partial": 1, "high": 2}


@dataclass(slots=True)
class Surplus:
    """Possible surplus per quarter hour (Wh), for the quarters whose production is known.

    `claimed` is what already planned runs use, so overlapping runs never count
    the same sunshine twice.
    """

    gross: dict[datetime, float]
    claimed: dict[datetime, float] = field(default_factory=dict)

    def available(self, quarter: datetime) -> float | None:
        produced = self.gross.get(quarter)
        if produced is None:
            return None
        surplus = produced - ASSUMED_BASE_LOAD_W * STEP.total_seconds() / 3600
        return max(surplus - self.claimed.get(quarter, 0.0), 0.0)

    def coverage(
        self, start: datetime, quarters: int, energy_kwh: float
    ) -> tuple[Level, dict[datetime, float]] | None:
        """The level of a run and the surplus it would claim; None if any quarter is unknown."""
        per_quarter = energy_kwh * 1000 / quarters
        used: dict[datetime, float] = {}
        covered = 0.0
        for index in range(quarters):
            quarter = (start + index * STEP).astimezone(UTC)
            available = self.available(quarter)
            if available is None:
                return None
            take = min(per_quarter, available)
            used[quarter] = take
            covered += take
        share = covered / (energy_kwh * 1000)
        level: Level = (
            "high"
            if share >= HIGH_SHARE
            else "partial"
            if share >= PARTIAL_SHARE
            else "none"
        )
        return level, used

    def claim(self, used: Mapping[datetime, float]) -> None:
        for quarter, amount in used.items():
            self.claimed[quarter] = self.claimed.get(quarter, 0.0) + amount


def surplus_from_block(block: Mapping[str, object] | None) -> Surplus | None:
    """Usable only from a fresh production block; stale or missing means price-only."""
    if not block or block.get("provenance") != "real":
        return None
    hourly = block.get("hourly")
    if not isinstance(hourly, list):
        return None
    slices: dict[datetime, float] = {}
    for hour in hourly:
        if not isinstance(hour, Mapping):
            continue
        start = _instant(hour.get("start"))
        state = hour.get("state")
        if start is None:
            continue
        if state == "night":
            energies: list[float] = [0.0] * 6
        elif state == "estimated" and _is_slices(hour.get("slicesWh")):
            energies = [float(v) for v in hour["slicesWh"]]
        else:
            continue
        for index, energy in enumerate(energies):
            slices[start + index * SLICE] = energy
    gross: dict[datetime, float] = {}
    for begin in sorted(slices):
        quarter = _quarter(begin)
        if quarter in gross:
            continue
        total = _quarter_energy(slices, quarter)
        if total is not None:
            gross[quarter] = total
    return Surplus(gross) if gross else None


def _quarter(instant: datetime) -> datetime:
    return instant.replace(
        minute=instant.minute - instant.minute % 15, second=0, microsecond=0
    )


def _quarter_energy(
    slices: Mapping[datetime, float], quarter: datetime
) -> float | None:
    """Production over one quarter hour, proportioned from 10-minute slices."""
    total = 0.0
    covered = timedelta()
    # Slices sit on the ten-minute grid; start with the one that holds the quarter's start.
    begin = quarter.replace(minute=quarter.minute - quarter.minute % 10)
    while begin < quarter + STEP:
        energy = slices.get(begin)
        if energy is not None:
            overlap = min(begin + SLICE, quarter + STEP) - max(begin, quarter)
            if overlap > timedelta():
                total += energy * overlap / SLICE
                covered += overlap
        begin += SLICE
    return total if covered == STEP else None


def _is_slices(value: object) -> bool:
    return isinstance(value, list) and len(value) == 6


def _instant(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else None
