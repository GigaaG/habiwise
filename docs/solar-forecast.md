# Solar production forecast

Habiwise can estimate how much electricity your photovoltaic (PV) installation
will generate today and tomorrow. The estimate is **modelled gross production**
from your installation, the sun's position and the stored weather forecast. It
needs no inverter, meter or other hardware, and it makes no network request.

Status: implemented are the model and command (Task 031A), the Studio production
view (031B) and a first [setup wizard](solar-wizard.md) (031D). Not yet implemented:
solar-aware advice (031C), measured production, forecast archive and calibration, and
local shading ([#95](https://github.com/GigaaG/habiwise/issues/95),
[#96](https://github.com/GigaaG/habiwise/issues/96),
[#97](https://github.com/GigaaG/habiwise/issues/97)).

You can create the installation file with the [visual setup wizard](solar-wizard.md)
or edit it by hand.

## Quick start

```sh
cp solar.example.toml solar.local.toml     # Git ignores *.local.toml; edit it
uv run --locked python -m habiwise.morning_studio household.local.toml --refresh
uv run --locked python -m habiwise.solar_forecast household.local.toml --solar solar.local.toml
```

The second command is the only one that contacts Open-Meteo (one request, at
most one per 15 minutes, as in Morning Studio). It stores the forecast,
including hourly irradiance, in `prototypes/morning-studio/data/live.local.json`.
The solar command only reads that file. Use `--output-dir` if you keep the
snapshot elsewhere and `--hourly` for every hour. Exit status: 0 for a forecast
(also partial or stale), 1 when no forecast can be given, 2 for configuration
errors or an unreadable snapshot. An older snapshot without irradiance is
reported as such until you refresh it once.

## Installation file

`solar.local.toml` is private and local; [`solar.example.toml`](../solar.example.toml)
is fictional. All angles use one convention:

| Quantity | Convention |
| --- | --- |
| Azimuth | Degrees clockwise from **true north**: north 0, east 90, south 180, west 270 (0 up to, not including, 360) |
| Tilt | Degrees from horizontal: flat 0, vertical 90 |
| Capacity | Installed DC capacity in watt-peak (`capacity_wp`), the sum of module ratings; individual panels need not be listed |
| Inverter | `ac_rating_w`: the maximum AC output; arrays name their inverter with `inverter` |

Support for one or more arrays on one or more inverters covers east-west
roofs, several roof surfaces, flat-roof racks, garage roofs, vertical and
balcony panels and ground mounts. No country, hemisphere, south-facing roof or
inverter brand is assumed. Arrays that share an inverter share its AC limit.

Each array: `id`, optional `name`, `inverter`, `capacity_wp`, `azimuth_deg`,
`tilt_deg`, optional `mounting` (`open_rack`, `close_mount`, `insulated_back`),
`system_loss_fraction`, `temperature_coefficient_per_k` and `shade` (`none` or
`some`: what the household says; recorded, **not yet counted** in the
forecast). The wizard also writes `roof_ref`, an opaque mark of the chosen roof
face so that it recognises it again; it does not affect the forecast. Optional
`[site]`:
`albedo` and `elevation_m`. Optional `revision` is yours to raise when you
change the file. Unknown fields, ranges, duplicates and unused inverters are
rejected, and messages never repeat what you typed.

**Provenance.** A bare number is *confirmed*. Write a table to say otherwise:
`tilt_deg = { value = 35, source = "estimated", basis = "typical pitched roof" }`.
`source` is `confirmed` (measured or documented), `derived` (computed from
geometry or imagery; correct it by editing the value and setting `confirmed`)
or `estimated` (a documented assumption such as a typical roof pitch, never a
measurement). Capacity, azimuth and tilt are required: Habiwise never invents
them. The few other defaults (loss 14 %, temperature coefficient −0.35 %/K,
mounting `close_mount`, inverter efficiency 0.96, albedo 0.2, elevation 0 m)
are applied when omitted and reported as `assumed`. The forecast lists every
value that is not confirmed. A future wizard (031D) can write this same file
without depending on any imagery or building-data provider.

## Model

Habiwise implements a small chain of published models directly, following the
definitions and constants of [pvlib-python](https://pvlib-python.readthedocs.io/)
(BSD-3-Clause). pvlib itself is **not** a dependency.

| Step | Model |
| --- | --- |
| Sun position | Astral through `SolarGeometry` (offline, geometric elevation, no refraction) |
| Plane-of-array irradiance | Hay-Davies transposition of DNI, DHI and GHI; ground reflection from GHI and albedo |
| Incidence angle | ASHRAE modifier (b₀ = 0.05) on the direct beam only |
| Cell temperature | Sandia (SAPM) from irradiance, air temperature and 10 m wind; coefficients follow `mounting` |
| DC power | PVWatts: capacity × irradiance/1000 × (1 + γ (T − 25 °C)), then `1 − system loss` once |
| AC power | PVWatts inverter curve, clipped at the AC rating, per inverter |
| Clear sky | Ineichen-Perez, Linke turbidity 3.0, Kasten-Young air mass |

Why not pvlib: it is excellent and BSD-3 licensed, but depends on numpy, pandas
and scipy (about 280 MB installed with h5py and requests, measured on Linux
x86-64, and about 0.6 s to import) for roughly 150 lines of formulas, in a
project whose runtime has two small dependencies and targets a Raspberry Pi.
Each model above is a short, published formula. pvlib 0.16.1 is the independent
reference for the tests (`scripts/solar_reference_values.py`). Native Raspberry
Pi validation of the whole project stays in [#50](https://github.com/GigaaG/habiwise/issues/50);
this module is pure Python and adds no dependency, so it adds no new
platform risk. Windows is covered by the same CI as the rest.

**No double counting.** Weather enters only through the forecast irradiance:
there is no cloud multiplier. Temperature loss is applied once through the cell
temperature, system losses once on DC, inverter losses once in the AC curve,
and clipping once per inverter on the summed DC of its arrays. With a shared
inverter, AC output is split between its arrays in proportion to their DC at
each 10-minute step; per-array AC is that allocation, not a measurement. Per
array DC is the independent quantity.

## Time and energy

- Open-Meteo irradiance values are **means over the hour ending at the valid
  time**; temperature and wind are instants at that time
  ([weather guide](integrations/open-meteo.md#variables-and-units)). The native
  weather resolution is one hour and every interval in the result is one hour.
  Habiwise never shows hourly weather as 15-minute weather.
- Inside an hour the sun position is sampled every 10 minutes. The hourly mean
  irradiance is held constant over the sunlit part of the hour (divided by the
  sunlit fraction, so sunrise and sunset hours keep their energy). Clipping is
  applied at that 10-minute step. A slice whose midpoint is below the horizon
  but whose edge is above it (sunrise or sunset inside the slice) is sampled at
  its sunniest edge, so an hour that contains daylight is never classified as
  dark. This subdivision adds no weather information and is exposed only as
  `sub_steps`, so day boundaries inside an hour and "after now" are exact.
- Power is in watts and energy in watt-hours: energy = mean power × the actual
  interval duration. Instants are timezone-aware; days are local dates and are
  23 or 25 hours long around daylight saving changes. Forecast hours stay
  UTC-aligned, so in zones such as Asia/Kolkata (UTC+5:30), Asia/Kathmandu
  (UTC+5:45) or Australia/Adelaide (UTC+9:30/+10:30) an hour can contain local
  midnight. Each 10-minute sub-step is assigned to the local date of its own
  midpoint, so the hour is split between the two days, energy is neither lost nor
  counted twice, and a day's boundary is resolved to within 5 minutes. High
  latitudes need no special case: continuous daylight has no night hours, and
  polar night is a complete day of zero.
- Past intervals that the stored forecast still contains remain forecasts, not
  measured production.
- The Open-Meteo forecast response supplies no model run time, so
  `model_initialized_at` is `None`. Retrieval and creation times are never
  substituted for it.

## States and completeness

Each hour is exactly one of: **estimated** (modelled from forecast irradiance),
**night** (the sun is below the horizon throughout: physically zero), or
**unknown** (daylight but irradiance, temperature or wind is missing or not in
the stored forecast; never treated as zero).

These daily quantities are kept separate and none of them is measured output:

| Quantity | Meaning |
| --- | --- |
| `full_day_energy_wh` | Estimate for the whole local day. Present only when every daylight hour has forecast data (`complete`). |
| `covered_energy_wh` | Sum over the hours that have forecast data. With partial coverage it is **not** a bound on the day's production. |
| `remaining_energy_wh` | Estimate from now to the end of the day; `remaining_complete` says whether every later daylight hour is known. |
| `clear_sky_energy_wh` | Cloud-free reference for the whole day. |
| Measured production | Not available yet (#95); nothing here is compared with it. |

The stored forecast starts at the next hour, so daylight hours of today that
have already passed are unknown and today is reported as partially covered.
Tomorrow is complete. `peak` is the highest covered hour of the whole day and
may lie in the past; `remaining_peak` only considers hours that have not ended
and is the one to use for anything that looks ahead. It is the mean power over the
part of the hour that is still to come (an hour that is almost over reports only
its remaining slices) and is absent when nothing at or above 0.5 W remains.
`peak` is an hourly mean, not an instantaneous peak. Powers under 1 kW and
energies under 1 kWh are shown in W and Wh. Very weak light can give DC output
but no AC output, because the PVWatts inverter curve loses a large share at very
low load; this is in the model, not a display artefact.

Availability is `available`, `partial` (some future hour unknown) or
`unavailable` with a reason (`installation-missing`, `not-refreshed`,
`home-changed`, `simulated`, `weather-expired`, `weather-without-irradiance`).
Weather older than two hours (the weather briefing's freshness window) is
labelled `stale` and still shown; invalid configuration is an error, not a
forecast.

## Earlier hours of today

Task 031B added `past_hours=26` next to `forecast_hours=49` in the one existing
Open-Meteo request (a local day is at most 25 hours). Checked against the
official [forecast documentation](https://open-meteo.com/en/docs) and
[pricing page](https://open-meteo.com/en/pricing): both are documented hourly
range parameters counted from the current hour; `shortwave_radiation` and the
direct and diffuse variables are preceding-hour means; and a request only counts
as more than one call above 10 variables or two weeks, in fractions, so about
three days of data adds no call weight. Not verified: whether earlier hours of
the KNMI model are analyses or forecasts, so they are **model estimates** and
labelled so, never measured production. They are stored as `weather.earlier`
(kept for 30 hours across rebuilds) and make today's full-day total complete.

## Clear-sky reference

Alongside the forecast, each hour has a cloud-free value for the same
installation, computed without any weather (fixed 20 °C and 1 m/s), so it exists
for the whole local day even without a stored forecast. It is a comparison
baseline and a plausibility check for orientations, **not a guaranteed
maximum**: forecast irradiance can exceed it briefly through cloud
enhancement, and its turbidity is a fixed assumption.

## Output

`solar_forecast.forecast_solar(installation, geometry, weather, now)` returns a
frozen, presentation-neutral `SolarForecast`: creation time, weather provider,
model, retrieval time and freshness, method and version, installation
fingerprint and revision (a content hash; the private file stays local),
assumptions, validity window, hourly `IntervalForecast` records (expected and
clear-sky DC/AC power and energy, per array and per inverter, clipped energy,
state and reason) and `DayForecast` records for today and tomorrow (energy,
remaining, completeness, peak, per-array energy, clear-sky energy). Studio,
native clients, energy intelligence and a future forecast archive consume this
one model. It claims gross production only, not household surplus, savings or
accuracy.

## Limitations

Not modelled: shading from buildings and trees (#97), chimneys and dormers,
snow, dirt beyond the default loss, curtailment, degradation, inverter
specifics beyond the PVWatts curve, bifacial gain and cloud enhancement. Tilt,
azimuth and capacity are only as good as their provenance. Weather forecast
error carries straight into the result; no confidence interval is given because
no justified method exists yet. Air temperature is the instant at the end of
each hour; the sun position uses geometric elevation (no refraction), and
production is modelled only while the sun's centre is above the horizon. The
Open-Meteo derivation of DNI and DHI from GHI, and whether KNMI's native field
is GHI itself, were not independently verified in the development environment
(the host was not reachable); the repository's existing integration notes
apply. Weather coverage follows the configured KNMI HARMONIE AROME Netherlands
model (Netherlands and Belgium); the solar model itself works anywhere.

## Validation

1. **Mathematical and physical consistency** (offline tests): energy equals
   power times time and sums over arrays, inverters, hours and days; shared
   inverters clip together and conserve allocation; night is zero; missing
   data is unknown; local days have their true length (23, 24, 25 hours) in
   Europe/Amsterdam across both DST changes, Asia/Kolkata, Asia/Kathmandu,
   Australia/Adelaide and at 65-70°N including midnight sun and polar night;
   an hour containing sunrise or sunset is never dark; east, south, west, north, flat and vertical arrays peak and
   scale as geometry demands in both hemispheres and seasons; DST days have
   23/25 hours; hot modules produce less; clear-sky and weather series agree
   under clear weather.
2. **Established reference calculations:** each building block is compared
   with pvlib-python 0.16.1 values (clear sky, transposition, incidence modifier,
   cell temperature, DC, inverter, extraterrestrial irradiance).
3. **Installation-level accuracy: not validated.** Compare with your own
   inverter readings before relying on numbers. A PVGIS or Forecast.Solar
   benchmark was considered and not run (no provider integration and no
   network in the development environment). Performance was not measured on a
   Raspberry Pi (a two-day forecast takes a fraction of a second on the x86-64
   development machine, which says nothing about a Pi); loose plausibility bounds (about
   5-8 kWh per kWp on a clear June day at 52°N) are tested instead.

Windows: pure Python, same CI as the rest. Raspberry Pi: not run natively ([#50](https://github.com/GigaaG/habiwise/issues/50)).

## Windows smoke test

In PowerShell, from the repository root, with your household file `household.local.toml`:

```powershell
Copy-Item solar.example.toml solar.local.toml
notepad solar.local.toml        # enter your arrays, inverter and tilt; mark guesses as estimated
uv run --locked python -m habiwise.morning_studio household.local.toml --refresh
uv run --locked python -m habiwise.solar_forecast household.local.toml --solar solar.local.toml
uv run --locked python -m habiwise.solar_forecast household.local.toml --solar solar.local.toml --hourly
```

If you already refreshed within the last two hours, skip the third command
(it makes one Open-Meteo request and respects the 15-minute cooldown). Check
that: the capacity and inverter totals match your installation; night hours are
zero; east arrays peak earlier than west arrays; today is `partial` once
the morning has passed and tomorrow is `complete`; the clear-sky reference is
above the forecast on cloudy days; a stale or missing snapshot is named
plainly. Compare tomorrow's total with your inverter's history after the fact,
which is manual for now.
