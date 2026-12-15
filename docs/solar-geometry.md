# Solar geometry and daylight

Habiwise calculates solar position and daily daylight locally from the
[Home Profile](configuration.md#home-profile). It uses manual coordinates first,
then coordinates from a matching resolved address in the local cache. If both
are unavailable, the command reports that coordinates are required. The
calculation makes no network requests and emits no address or coordinates.

## Run the CLI

Use a local household TOML. This example uses a fictional profile.

```toml
[home]
country_code = "NL"
timezone = "Europe/Amsterdam"

[home.coordinates]
latitude = 52.3
longitude = 5.1
```

```sh
uv run --locked python -m habiwise.solar_geometry household.local.toml
uv run --locked python -m habiwise.solar_geometry household.local.toml --instant 2026-03-29T12:00:00+02:00
uv run --locked python -m habiwise.solar_geometry household.local.toml --date 2026-10-25 --path-minutes 120
```

The default uses the current instant. An ISO 8601 `--instant` must include a
valid UTC offset or `Z`. The CLI identifies malformed timestamps without
printing their values. The configured timezone determines the local date. Use
`--date YYYY-MM-DD` for daily information alone and add `--path-minutes` to
print path samples. The CLI accepts intervals from 1 to 1440 minutes and prints
timestamps with UTC offsets so repeated local times are distinguishable.

## Use from Python

Construct `SolarGeometry(Coordinates(latitude, longitude), ZoneInfo(...))` or
use `SolarGeometry.from_home(profile)`. Coordinates are WGS84 decimal degrees,
positive north and east, with inclusive bounds of ±90° latitude and ±180°
longitude. The methods return immutable results.

- `position_at(instant)` gives the geometric elevation and true-north azimuth,
  both in degrees. Azimuth increases clockwise and is normalized to
  [0°, 360°). Elevation is positive above the ideal horizon. The returned
  timestamp is expressed in the configured timezone.
- `daily(local_date)` gives the first sunrise, sunset and solar noon on that
  date, the daylight intervals and total elapsed daylight, the signed change
  from the preceding local calendar date, and morning and evening intervals
  for each twilight and light band.
- `path(local_date, interval)` returns a tuple of positions. The interval is a
  `timedelta` between one minute and 24 hours inclusive. Samples start at the
  beginning of the date and advance by fixed elapsed steps. The next date's
  boundary is excluded.
- `remaining_daylight(instant)` sums the daylight portions from the instant to
  the end of its local date. Time until sunset measures elapsed time to the
  first sunset at or after the instant on that date. It can include nighttime
  before sunrise and is absent when there is no such sunset.

Both instant methods require timezone-aware datetimes. Daily methods work
from the first local midnight to the first midnight of the following date,
using the first valid instant if midnight was skipped. Timestamp ordering and
durations use UTC, including across 23- and 25-hour days. A date skipped
entirely has an empty path, zero daylight and no events. Historical offset
rollbacks that return to the preceding date after its successor has started
follow the first-midnight boundary convention. The calendar calculations
require a three-day margin at either end of Python's date range for timezone
conversion and neighboring ephemeris dates.

## Astronomical definitions

Thresholds apply to the geometric elevation of the Sun's center at sea level.

| Quantity | Elevation or event |
| --- | --- |
| Daylight | At or above −0.833°. Sunrise is the upward crossing and sunset is the downward crossing. |
| Solar noon | Astral's estimate of upper meridian transit. |
| Civil twilight | −6° to −0.833°. |
| Nautical twilight | −12° to −6°. |
| Astronomical twilight | −18° to −12°. |
| Golden hour | −4° to +6°. |
| Blue hour | −6° to −4°. |

The daylight threshold approximates the upper limb of the Sun meeting a flat
horizon. It includes a conventional allowance for apparent solar radius and
standard horizon refraction. Position and all threshold searches use geometric
elevation with Astral's atmospheric refraction correction disabled. Civil,
nautical and astronomical twilight are consecutive bands. Golden and blue
hour follow Astral's photographic conventions and can overlap twilight or
daylight. Morning means rising elevation and evening means falling elevation.
[US Naval Observatory definitions](https://aa.usno.navy.mil/faq/RST_defs)
· [Astral definitions](https://github.com/sffjunkie/astral/blob/3.2/src/docs/index.rst)

Intervals are half-open and clipped to the local date. A band can have a partial
interval when the Sun turns within its bounds or the date ends before it
leaves the band. Empty tuples represent absent intervals and `None` represents
an absent crossing or transit. At polar latitudes, a full civil day can be in
daylight or darkness with neither a sunrise nor a sunset. There can also be
just one crossing, or separate daylight intervals at the beginning and end of
the same date. Daylight totals use those intervals, so they remain meaningful
when one or both horizon crossings are absent.

## Library and accuracy

Astral 3.2 provides solar position and meridian transit using a documented
NOAA-derived implementation. Its Apache-2.0 terms permit use in this project
with the upstream license retained in the dependency distribution. Its
universal pure-Python wheel works without compiled astronomy code, downloaded
ephemerides or services. On Python 3.12 its only conditional runtime
dependency is the existing Windows `tzdata`; Linux and Raspberry Pi use the
host's IANA data. Version 3.2 dates to November 2022 and has a long-standing
API and documented source. Releases are infrequent, so the project locks the
evaluated version and validates upgrades against independent fixtures.
[Astral package metadata](https://pypi.org/project/astral/3.2/)
· [Astral license](https://github.com/sffjunkie/astral/blob/3.2/LICENSE)
· [Astral calculation provenance](https://github.com/sffjunkie/astral/blob/3.2/src/docs/index.rst#thanks)
· [NOAA calculation details](https://gml.noaa.gov/grad/solcalc/calcdetails.html)

Habiwise searches the Astral elevation curve for thresholds and refines local
maxima and minima to recover short intervals when their endpoints fall between
hourly probes. The search operates at one-second resolution, which is an output
granularity. Tangencies and closely spaced turning points can be missed,
especially at extreme latitudes. At shallow crossing angles a small elevation
error can shift event times significantly or change whether a crossing occurs.
Astral clamps latitude to ±89.8° internally and uses a fallback azimuth when
the horizontal direction is ill-conditioned, such as near the zenith or nadir.
Azimuth at a geographical pole is coordinate-dependent. IANA database versions
may differ for historical or future dates.
[Astral solar implementation](https://github.com/sffjunkie/astral/blob/3.2/src/astral/sun.py)

Offline tests check geometric elevation and azimuth against the NREL Solar
Position Algorithm Appendix A example within 0.05°, and horizon event times
against southern NREL SPA and northern USNO values reproduced in pvlib within
two minutes. These tolerances apply to the reference cases. They are wider than
the tests' reference precision to account for the different ephemeris,
model assumptions and minute-rounded USNO times.
[NREL technical report](https://www.osti.gov/biblio/15003974)
· [Published reference fixtures](https://github.com/pvlib/pvlib-python/blob/b0261797e327be23a071d756a703b94e0faccda9/tests/test_spa.py)

Astronomical solar position does not establish actual local visibility,
irradiance, shadowing, heating or photovoltaic production. Local terrain and
obstructions, atmospheric conditions and the receiving surface all matter.
