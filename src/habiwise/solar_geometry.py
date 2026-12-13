"""Calculate offline solar position and daylight for a configured household."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from astral import Observer
from astral.sun import noon, zenith_and_azimuth

from habiwise.home import Coordinates, HomeProfile
from habiwise.startup import ConfigurationError, load_home_profile

_SECOND = timedelta(seconds=1)
_MINUTE = timedelta(minutes=1)
_HOUR = timedelta(hours=1)
_DAY = timedelta(days=1)
_ZERO = timedelta()
_DAYLIGHT_ELEVATION = -0.833


@dataclass(frozen=True)
class SolarPosition:
    instant: datetime
    azimuth_deg: float
    elevation_deg: float


@dataclass(frozen=True)
class SolarInterval:
    start: datetime
    end: datetime

    @property
    def duration(self) -> timedelta:
        return self.end.astimezone(UTC) - self.start.astimezone(UTC)


@dataclass(frozen=True)
class SolarBands:
    morning: tuple[SolarInterval, ...]
    evening: tuple[SolarInterval, ...]


@dataclass(frozen=True)
class DailySolar:
    local_date: date
    sunrise: datetime | None
    sunset: datetime | None
    solar_noon: datetime | None
    daylight_intervals: tuple[SolarInterval, ...]
    daylight_duration: timedelta
    daylight_change: timedelta
    civil_twilight: SolarBands
    nautical_twilight: SolarBands
    astronomical_twilight: SolarBands
    golden_hour: SolarBands
    blue_hour: SolarBands


@dataclass(frozen=True)
class RemainingDaylight:
    remaining_daylight: timedelta
    time_until_sunset: timedelta | None


@dataclass(frozen=True)
class SolarGeometry:
    """Solar calculations at sea level using the supplied local calendar."""

    coordinates: Coordinates
    timezone: ZoneInfo

    def __post_init__(self) -> None:
        Coordinates.parse(self.coordinates.latitude, self.coordinates.longitude)
        if not isinstance(self.timezone, ZoneInfo):
            raise ValueError("The solar calendar requires an IANA timezone.")

    @classmethod
    def from_home(cls, profile: HomeProfile | None) -> SolarGeometry:
        coordinates = profile.coordinates if profile is not None else None
        if profile is None or coordinates is None:
            raise ValueError(
                "Solar calculations require configured or cached home coordinates."
            )
        return cls(coordinates, profile.timezone)

    def position_at(self, instant: datetime) -> SolarPosition:
        """Return geometric elevation and true-north azimuth for an aware instant."""
        return self._position(self._observer(), _utc(instant))

    def daily(self, local_date: date) -> DailySolar:
        """Summarize crossings and elapsed time within the requested local date."""
        start, end = self._bounds(local_date)
        observer = self._observer()
        day = _SolarDay(observer, start, end)
        previous = _SolarDay(observer, self._midnight(local_date - _DAY), start)
        daylight, rises, sets = day.daylight()
        previous_daylight, _, _ = previous.daylight()
        return DailySolar(
            local_date=local_date,
            sunrise=rises[0].astimezone(self.timezone) if rises else None,
            sunset=sets[0].astimezone(self.timezone) if sets else None,
            solar_noon=_local_noon(observer, start, end, self.timezone),
            daylight_intervals=tuple(self._local(interval) for interval in daylight),
            daylight_duration=_duration(daylight),
            daylight_change=_duration(daylight) - _duration(previous_daylight),
            civil_twilight=self._bands(day, -6, _DAYLIGHT_ELEVATION),
            nautical_twilight=self._bands(day, -12, -6),
            astronomical_twilight=self._bands(day, -18, -12),
            golden_hour=self._bands(day, -4, 6),
            blue_hour=self._bands(day, -6, -4),
        )

    def path(self, local_date: date, interval: timedelta) -> tuple[SolarPosition, ...]:
        """Sample local midnight inclusive to the next date's boundary exclusive."""
        if not isinstance(interval, timedelta) or not _MINUTE <= interval <= _DAY:
            raise ValueError(
                "The solar path sampling interval must be 1 minute to 24 hours."
            )
        start, end = self._bounds(local_date)
        observer = self._observer()
        count = -((start - end) // interval)
        return tuple(
            self._position(observer, start + step * interval) for step in range(count)
        )

    def remaining_daylight(self, instant: datetime) -> RemainingDaylight:
        """Return remaining daylight and elapsed time to the next sunset today."""
        utc = _utc(instant)
        start, end = self._bounds(utc.astimezone(self.timezone).date())
        daylight, _, sets = _SolarDay(self._observer(), start, end).daylight()
        remaining = sum(
            (
                interval.end - max(utc, interval.start)
                for interval in daylight
                if utc < interval.end
            ),
            _ZERO,
        )
        until_sunset = next((sunset - utc for sunset in sets if sunset >= utc), None)
        return RemainingDaylight(remaining, until_sunset)

    def _observer(self) -> Observer:
        return Observer(self.coordinates.latitude, self.coordinates.longitude)

    def _position(self, observer: Observer, utc: datetime) -> SolarPosition:
        zenith, azimuth = zenith_and_azimuth(observer, utc, with_refraction=False)
        return SolarPosition(utc.astimezone(self.timezone), azimuth % 360, 90 - zenith)

    def _bounds(self, local_date: date) -> tuple[datetime, datetime]:
        if not isinstance(local_date, date) or isinstance(local_date, datetime):
            raise ValueError("Supply a local calendar date.")
        if not date.min + 3 * _DAY <= local_date <= date.max - 3 * _DAY:
            raise ValueError("The local calendar date is outside the supported range.")
        return self._midnight(local_date), self._midnight(local_date + _DAY)

    def _midnight(self, local_date: date) -> datetime:
        local = datetime.combine(local_date, time.min, self.timezone)
        first = local.astimezone(UTC)
        if first.astimezone(self.timezone) == local:
            return first
        # A forward transition can skip midnight or the entire local date.
        other = local.replace(fold=1).astimezone(UTC)
        return _first_true(
            min(first, other),
            max(first, other),
            lambda instant: instant.astimezone(self.timezone).date() >= local_date,
        )

    def _local(self, interval: SolarInterval) -> SolarInterval:
        return SolarInterval(
            interval.start.astimezone(self.timezone),
            interval.end.astimezone(self.timezone),
        )

    def _bands(self, day: _SolarDay, lower: float, upper: float) -> SolarBands:
        morning, evening = day.bands(lower, upper)
        return SolarBands(
            tuple(map(self._local, morning)), tuple(map(self._local, evening))
        )


def _utc(instant: datetime) -> datetime:
    if not isinstance(instant, datetime) or instant.utcoffset() is None:
        raise ValueError("Supply a timezone-aware instant.")
    try:
        return instant.astimezone(UTC)
    except OverflowError:
        raise ValueError("The instant is outside the supported range.") from None


def _duration(intervals: tuple[SolarInterval, ...]) -> timedelta:
    return sum((interval.duration for interval in intervals), _ZERO)


def _local_noon(
    observer: Observer, start: datetime, end: datetime, zone: ZoneInfo
) -> datetime | None:
    if start == end:
        return None
    # Astral anchors transit to a UTC calculation date. At either extreme
    # longitude the resulting transit can fall on a neighboring UTC date.
    utc_date = start.date() - _DAY
    while utc_date <= end.date() + _DAY:
        transit = noon(observer, utc_date)
        if start <= transit < end:
            return transit.astimezone(zone)
        utc_date += _DAY
    return None


def _first_true(
    start: datetime, end: datetime, predicate: Callable[[datetime], bool]
) -> datetime:
    """Bisect a false-to-true predicate at Astral's one-second resolution."""
    while start < end:
        midpoint = start + ((end - start) // _SECOND // 2) * _SECOND
        if predicate(midpoint):
            end = midpoint
        else:
            start = midpoint + _SECOND
    return end


@dataclass(frozen=True)
class _Arc:
    start: datetime
    end: datetime
    rising: bool


class _SolarDay:
    """Work in UTC and find crossings of Astral's geometric elevation."""

    def __init__(self, observer: Observer, start: datetime, end: datetime) -> None:
        self.observer = observer
        self.start = start
        self.end = end
        self.arcs = self._arcs() if start < end else ()

    def _elevation(self, instant: datetime) -> float:
        zenith, _ = zenith_and_azimuth(self.observer, instant, with_refraction=False)
        return 90 - zenith

    def _arcs(self) -> tuple[_Arc, ...]:
        # Include an hour on each side so a turn just inside a date boundary
        # still has samples on both sides. Refine both peaks and troughs so a
        # short threshold crossing between hourly samples can be recovered.
        start, end = self.start - _HOUR, self.end + _HOUR
        samples = [start + step * _HOUR for step in range((end - start) // _HOUR + 1)]
        if samples[-1] < end:
            samples.append(end)
        heights = [self._elevation(instant) for instant in samples]
        turns = [start]
        for index in range(1, len(samples) - 1):
            before, current, after = heights[index - 1 : index + 2]
            peak = before < current >= after
            trough = before > current <= after
            if peak or trough:
                turns.append(
                    self._extremum(samples[index - 1], samples[index + 1], peak)
                )
        turns.append(end)
        return tuple(
            _Arc(left, right, self._elevation(left) < self._elevation(right))
            for left, right in zip(turns, turns[1:])
        )

    def _extremum(self, start: datetime, end: datetime, peak: bool) -> datetime:
        def score(instant: datetime) -> float:
            elevation = self._elevation(instant)
            return elevation if peak else -elevation

        while end - start > 2 * _SECOND:
            step = ((end - start) // _SECOND // 3) * _SECOND
            left, right = start + step, end - step
            if score(left) < score(right):
                start = left
            else:
                end = right
        return max(
            (start + step * _SECOND for step in range((end - start) // _SECOND + 1)),
            key=score,
        )

    def _crossing(self, arc: _Arc, threshold: float) -> datetime:
        return _first_true(
            arc.start,
            arc.end,
            lambda instant: (self._elevation(instant) >= threshold) == arc.rising,
        )

    def daylight(
        self,
    ) -> tuple[tuple[SolarInterval, ...], tuple[datetime, ...], tuple[datetime, ...]]:
        intervals: list[SolarInterval] = []
        rises: list[datetime] = []
        sets: list[datetime] = []
        if not self.arcs:
            return (), (), ()
        lit_since = (
            self.start if self._elevation(self.start) >= _DAYLIGHT_ELEVATION else None
        )
        for arc in self.arcs:
            if (self._elevation(arc.start) >= _DAYLIGHT_ELEVATION) == (
                self._elevation(arc.end) >= _DAYLIGHT_ELEVATION
            ):
                continue
            crossing = self._crossing(arc, _DAYLIGHT_ELEVATION)
            if not self.start <= crossing < self.end:
                continue
            if arc.rising:
                rises.append(crossing)
                lit_since = crossing
            else:
                sets.append(crossing)
                if lit_since is not None and lit_since < crossing:
                    intervals.append(SolarInterval(lit_since, crossing))
                lit_since = None
        if lit_since is not None:
            intervals.append(SolarInterval(lit_since, self.end))
        return tuple(intervals), tuple(rises), tuple(sets)

    def bands(
        self, lower: float, upper: float
    ) -> tuple[list[SolarInterval], list[SolarInterval]]:
        morning: list[SolarInterval] = []
        evening: list[SolarInterval] = []
        for arc in self.arcs:
            first, last = (lower, upper) if arc.rising else (upper, lower)
            start = max(self.start, self._crossing(arc, first))
            end = min(self.end, self._crossing(arc, last))
            if start < end:
                (morning if arc.rising else evening).append(SolarInterval(start, end))
        return morning, evening


def _event(instant: datetime | None) -> str:
    return instant.isoformat() if instant is not None else "absent"


def _position_text(position: SolarPosition) -> str:
    return (
        f"{position.instant.isoformat()}  "
        f"Azimuth {position.azimuth_deg:.2f}°  Elevation {position.elevation_deg:.2f}°"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="Local household TOML configuration")
    reference = parser.add_mutually_exclusive_group()
    reference.add_argument("--date", metavar="YYYY-MM-DD", help="Local calendar date")
    reference.add_argument("--instant", help="ISO 8601 instant with a UTC offset")
    parser.add_argument(
        "--path-minutes", type=int, help="Print the path at this minute interval"
    )
    args = parser.parse_args(argv)
    try:
        site = SolarGeometry.from_home(load_home_profile(args.config))
        instant = datetime.now(UTC)
        if args.instant is not None:
            try:
                instant = datetime.fromisoformat(args.instant)
            except ValueError:
                raise ValueError(
                    "Supply an ISO 8601 instant with a UTC offset."
                ) from None
        if args.date is not None:
            try:
                local_date = date.fromisoformat(args.date)
            except ValueError:
                raise ValueError("Supply a local date in YYYY-MM-DD format.") from None
            position = None
            remaining = None
        else:
            position = site.position_at(instant)
            local_date = position.instant.date()
            remaining = site.remaining_daylight(instant)
        day = site.daily(local_date)
        path = (
            site.path(local_date, timedelta(minutes=args.path_minutes))
            if args.path_minutes is not None
            else None
        )
    except (ConfigurationError, ValueError, OverflowError) as error:
        print(f"Solar calculation error: {error}", file=sys.stderr)
        return 2

    print(f"Solar day {local_date} ({site.timezone.key})")
    print(f"Sunrise: {_event(day.sunrise)}")
    print(f"Solar noon: {_event(day.solar_noon)}")
    print(f"Sunset: {_event(day.sunset)}")
    print(f"Daylight: {day.daylight_duration}")
    delta = day.daylight_change
    print(
        f"Change from previous local day: {'+' if delta >= _ZERO else '-'}{abs(delta)}"
    )
    for label, band in (
        ("Civil twilight", day.civil_twilight),
        ("Nautical twilight", day.nautical_twilight),
        ("Astronomical twilight", day.astronomical_twilight),
        ("Golden hour", day.golden_hour),
        ("Blue hour", day.blue_hour),
    ):
        for direction, intervals in (
            ("morning", band.morning),
            ("evening", band.evening),
        ):
            times = ", ".join(
                f"{interval.start.isoformat()} to {interval.end.isoformat()}"
                for interval in intervals
            )
            print(f"{label} ({direction}): {times or 'absent'}")
    if position is not None and remaining is not None:
        print(_position_text(position))
        print(f"Remaining daylight: {remaining.remaining_daylight}")
        until_sunset = remaining.time_until_sunset
        print(
            f"Time until sunset: {until_sunset if until_sunset is not None else 'absent'}"
        )
    if path is not None:
        print(f"Solar path ({len(path)} samples)")
        for sample in path:
            print(_position_text(sample))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
