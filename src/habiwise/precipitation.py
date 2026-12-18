"""Provider-neutral precipitation model and the practical rain advice.

A radar adapter (`knmi_radar`) turns its files into a `Nowcast`: steps of five
minutes with an intensity in mm/h, each labelled an observation or a prediction.
This module knows no provider. Missing values are `None` and never become zero
rainfall; advice is only given where the numbers it rests on are complete.

A step is labelled by the end of the interval it covers: the step valid at 08:05
describes 08:00 to 08:05.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal

STEP = timedelta(minutes=5)
WET_MM_PER_HOUR = 0.1
"""From this intensity a step counts as rain. Below it radar mostly reports noise."""
LIGHT_BELOW = 2.5
MODERATE_BELOW = 7.5
"""Habiwise class limits in mm/h: light below 2.5, moderate below 7.5, else heavy."""
MAX_PLAUSIBLE_MM_PER_HOUR = 600.0
"""Larger radar values are treated as invalid, not as rain."""


class Kind(StrEnum):
    OBSERVED = "observed"
    FORECAST = "forecast"


@dataclass(frozen=True)
class Step:
    """Precipitation over the five minutes that end at `valid_at`."""

    valid_at: datetime
    kind: Kind
    intensity_mm_per_hour: float | None

    def __post_init__(self) -> None:
        if self.valid_at.utcoffset() is None:
            raise ValueError("valid_at needs a UTC offset.")
        value = self.intensity_mm_per_hour
        if value is not None and not 0.0 <= value <= MAX_PLAUSIBLE_MM_PER_HOUR:
            raise ValueError("Precipitation intensity is outside the plausible range.")

    @property
    def starts_at(self) -> datetime:
        return self.valid_at - STEP

    @property
    def accumulation_mm(self) -> float | None:
        """Millimetres in the five minutes, derived from the intensity."""
        value = self.intensity_mm_per_hour
        return None if value is None else value * STEP / timedelta(hours=1)


@dataclass(frozen=True)
class Source:
    provider: str
    dataset: str
    version: str
    licence: str
    attribution: str


@dataclass(frozen=True)
class Nowcast:
    """Local precipitation steps in time order, with the moment they describe."""

    steps: tuple[Step, ...]
    analysis_at: datetime
    """The end of the latest observed interval; later steps are predictions."""
    source: Source

    def __post_init__(self) -> None:
        times = [step.valid_at for step in self.steps]
        if times != sorted(set(times)):
            raise ValueError("Steps must be unique and in time order.")


def intensity_class(mm_per_hour: float | None) -> str | None:
    if mm_per_hour is None:
        return None
    if mm_per_hour < WET_MM_PER_HOUR:
        return "dry"
    if mm_per_hour < LIGHT_BELOW:
        return "light"
    return "moderate" if mm_per_hour < MODERATE_BELOW else "heavy"


@dataclass(frozen=True)
class RainAdvice:
    """What the next steps mean for going outside, as codes (clients write the words).

    `dry`: every step to `until` is known and dry. `rain-expected`: dry until
    `starts_at`, then rain. `raining`: rain now; it stops at `ends_at`, or is still
    falling at the end of the data when that is `None`. `incomplete`: steps are
    missing, so nothing is claimed after `known_until`; `state` says what the
    known part shows (`dry` or `raining`).
    """

    code: Literal["dry", "rain-expected", "raining", "incomplete", "unavailable"]
    now: datetime
    until: datetime | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    known_until: datetime | None = None
    state: Literal["dry", "raining"] | None = None
    peak_mm_per_hour: float | None = None
    intensity: str | None = None


def advise(nowcast: Nowcast, now: datetime) -> RainAdvice:
    """Practical advice from the steps still ahead of `now`."""
    ahead = [step for step in nowcast.steps if step.valid_at > now]
    if not ahead or ahead[0].starts_at - now > STEP:
        return RainAdvice("unavailable", now)
    known: list[Step] = []
    for step in ahead:
        if step.intensity_mm_per_hour is None:
            break
        if known and step.valid_at - known[-1].valid_at != STEP:
            break
        known.append(step)
    complete = len(known) == len(ahead)
    known_until = known[-1].valid_at if known else None
    if not known:
        return RainAdvice("unavailable", now)

    def wet(step: Step) -> bool:
        assert step.intensity_mm_per_hour is not None
        return step.intensity_mm_per_hour >= WET_MM_PER_HOUR

    first_wet = next((i for i, step in enumerate(known) if wet(step)), None)
    if first_wet is None:
        if complete:
            return RainAdvice("dry", now, until=known_until)
        return RainAdvice("incomplete", now, known_until=known_until, state="dry")
    start = max(known[first_wet].starts_at, now)
    first_dry = next(
        (i for i in range(first_wet, len(known)) if not wet(known[i])), None
    )
    episode = known[first_wet:first_dry]
    peak = max(s.intensity_mm_per_hour or 0.0 for s in episode)
    ends = known[first_dry].starts_at if first_dry is not None else None
    if first_wet == 0:
        if ends is None and not complete:
            return RainAdvice(
                "incomplete",
                now,
                known_until=known_until,
                state="raining",
                peak_mm_per_hour=peak,
                intensity=intensity_class(peak),
            )
        return RainAdvice(
            "raining",
            now,
            ends_at=ends,
            until=known_until if ends is None else None,
            peak_mm_per_hour=peak,
            intensity=intensity_class(peak),
        )
    return RainAdvice(
        "rain-expected",
        now,
        starts_at=start,
        ends_at=ends,
        peak_mm_per_hour=peak,
        intensity=intensity_class(peak),
    )
