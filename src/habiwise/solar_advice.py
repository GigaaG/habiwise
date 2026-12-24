"""Modelled solar production per quarter hour, from the snapshot's production block.

Only the `solarProduction` snapshot block is read (itself built from stored
weather); nothing here makes a request. The block holds *gross* modelled
production, not free surplus: the planner subtracts the household's own use.
A quarter is known only when every ten-minute slice that overlaps it is known
(estimated by the model, or night); unknown hours stay missing and are never
read as sunshine or as zero.
"""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

BASIS = "modelled-gross-minus-fixed-use"
STEP = timedelta(minutes=15)
SLICE = timedelta(minutes=10)


def production_w_from_block(
    block: Mapping[str, object] | None,
) -> dict[datetime, float] | None:
    """Gross watts per known quarter hour (UTC start); only from a fresh block."""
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
    # Energy over a quarter hour (Wh) times four is the average power (W).
    return {quarter: wh * 4 for quarter, wh in gross.items()} or None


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
