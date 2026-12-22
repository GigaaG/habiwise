# Open-Meteo weather forecast

Habiwise can fetch model-derived current conditions and 48 hourly forecast
points on demand. It requests Open-Meteo's Forecast API with
`models=knmi_harmonie_arome_netherlands`, the 2 km KNMI HARMONIE AROME
Netherlands model. Open-Meteo documents coverage for the Netherlands and
Belgium, hourly model output, hourly updates and a 60-hour forecast horizon.
Availability depends on the selected grid cell and incoming model data.
Habiwise pins the same model for both response sections.
[KNMI model documentation](https://open-meteo.com/en/docs/knmi-api)

## Configuration and CLI

Set a [Home Profile](../configuration.md#home-profile) with an IANA timezone
and either manual coordinates or a matching cached address resolution. Manual
coordinates take precedence. Address resolution is a separate, explicit
command.

```sh
uv run --locked python -m habiwise.weather_forecast household.local.toml
uv run --locked python -m habiwise.weather_forecast household.local.toml --all-hours
```

The first command displays current estimates and six hourly points. The
second displays all 48. Each forecast line shows air temperature,
precipitation, wind speed and the numeric weather code. Times include a
numeric UTC offset in the configured home timezone, so repeated hours around
a daylight saving transition remain distinct. The CLI writes fixed diagnostics
to stderr and exits with status 2 for configuration errors or 1 for provider
failures. An HTTP 400 can indicate that the location is outside model coverage.

The [Morning Studio snapshot](../morning-studio.md#local-data-snapshot) reuses
the same adapter through `python -m habiwise.morning_studio household.local.toml --refresh`.
It stores the forecast locally for offline reuse and makes no request within
15 minutes of its previous attempt. The stored hourly records include the
three irradiance means, which the [solar production forecast](../solar-forecast.md)
reads without further requests.

## Variables and units

Instant values apply at the valid timestamp. Preceding intervals end at that
timestamp. The hourly interval is one hour. The current section uses a
15-minute interval with values derived from hourly model data. Precipitation in
that section is a model-derived 15-minute total. Current gusts are interpolated
from hourly gust maxima. All current values are model estimates.

| Value | Open-Meteo field | Unit | Hourly semantics |
| --- | --- | --- | --- |
| Air temperature at 2 m | `temperature_2m` | °C | Instant |
| Relative humidity at 2 m | `relative_humidity_2m` | % | Instant |
| Apparent temperature | `apparent_temperature` | °C | Instant, derived from temperature, humidity, wind and radiation |
| Total precipitation water equivalent | `precipitation` | mm | Preceding-hour sum including rain, showers and snow |
| Wind speed and direction at 10 m | `wind_speed_10m`, `wind_direction_10m` | km/h, ° | Instant, derived from wind vector |
| Wind gust at 10 m | `wind_gusts_10m` | km/h | Preceding-hour maximum |
| Total cloud cover | `cloud_cover` | % | Instant |
| Weather code | `weather_code` | WMO code | Derived, instant for clouds and fog and preceding interval for precipitation |
| Dew point at 2 m | `dew_point_2m` | °C | Instant, derived |
| Mean sea-level and surface pressure | `pressure_msl`, `surface_pressure` | hPa | Instant, with surface pressure derived using terrain elevation |
| Low, middle and high cloud cover | `cloud_cover_low`, `cloud_cover_mid`, `cloud_cover_high` | % | Instant |
| Global horizontal irradiance (GHI) | `shortwave_radiation` | W/m² | Preceding-hour mean |
| Direct normal and diffuse horizontal irradiance (DNI and DHI) | `direct_normal_irradiance`, `diffuse_radiation` | W/m² | Preceding-hour means derived by Open-Meteo from GHI |

Current conditions request the first eight rows. The hourly result also
includes the remaining rows for Python consumers. Precipitation probability
requires ensemble data, and the documentation does not establish UV index
availability from this model. Habiwise omits both fields and calculates
sunrise, sunset and daylight duration through its offline solar integration.
[Forecast API variable reference](https://open-meteo.com/en/docs#hourly_parameter_definition)
· [KNMI variable derivation](https://open-meteo.com/en/docs/knmi-api#derived_variables)
· [Solar geometry](../solar-geometry.md)

## Window and provenance

Since Task 031B the request also sends `past_hours=26`, so the response holds 75
hourly rows (26 before, the current hour and 48 after). The 27 rows up to and
including the current hour are returned as `WeatherForecast.earlier`: model
estimates for the elapsed hours of the local day (used by the solar forecast),
never measurements, and not part of the 48-hour window below.

The API's `forecast_hours` parameter counts from the beginning of the provider's
current UTC hour. Habiwise requests 49 timestamps and drops that first point
to retain the next 48 hourly valid times. For example, a response generated
during the 10:00 UTC hour starts its retained forecast at 11:00 UTC. The
precipitation value at 11:00 covers 10:00 to 11:00 UTC.

Habiwise checks freshness against the UTC retrieval time after reading the
response. The current estimate must be valid at or before retrieval and at
most 30 minutes old. This inclusive tolerance is a Habiwise default that
allows for publication delays in the 15-minute estimates. The forecast
window expires when its final hourly point is at or before retrieval. An
expired window or an estimate outside the tolerance produces a provider
error before the CLI displays any weather. An accepted response retains all
48 source forecast points. If publication delay has carried the response
past the first hourly point, the CLI marks that point as elapsed.

The Python entry point `habiwise.open_meteo.fetch_forecast(Coordinates)`
returns a `WeatherForecast` with separate `CurrentConditions` and
`HourlyForecast` records. The result retains requested WGS84 coordinates and
the returned grid-cell center separately. Default Open-Meteo elevation
downscaling and grid selection apply. Current conditions and hourly
predictions both come from a weather model. The adapter returns immutable
records, aware UTC retrieval and valid times, units, aggregation semantics
and the selected model ID from the request.

The regular Forecast API response supplies valid times and API processing
duration (`generationtime_ms`). Model initialization and publication times
are absent in the result because this endpoint supplies neither. A valid
timestamp does not identify a particular model run. Missing measurements
remain `None` and display as “unavailable”. Zero is preserved as a value, and
unknown numerical weather codes are kept verbatim. Open-Meteo's JSON writer
encodes unavailable values as `null`.
[Forecast API response contract](https://open-meteo.com/en/docs#json_return_object)
· [Open-Meteo JSON writer source](https://github.com/open-meteo/open-meteo/blob/66b7784e4ae3613a0a39db6c76b563e63e8f2c80/Sources/App/Helper/Writer/JsonWriter.swift)

## Privacy, usage and attribution

One explicit command sends the effective coordinates to Open-Meteo over HTTPS.
The request uses the coordinates and forecast parameters. Your address and
configured timezone stay local. The client rejects redirects at the fixed
forecast endpoint. The command keeps forecasts in memory for the invocation.
Open-Meteo states that troubleshooting logs may contain
coordinates and are deleted after 90 days. The provider also documents that
it may collect IP addresses. [Open-Meteo terms and privacy policy](https://open-meteo.com/en/terms)

The free endpoint is for noncommercial use and requires no API key. Its terms
require fewer than 10,000 calls per day, 5,000 per hour and 600 per minute.
Open-Meteo can count one request as multiple calls when it requests more than
10 variables. Forecast data are offered under CC BY 4.0. When displaying or
redistributing the data, credit Open-Meteo and KNMI, link to Open-Meteo next to
the data, link to the license and indicate any changes such as local timestamp
formatting or window trimming.
[Open-Meteo terms](https://open-meteo.com/en/terms)
· [API call accounting](https://open-meteo.com/en/pricing)
· [Attribution guidance](https://open-meteo.com/en/licence)
· [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

## Validation status

The request parameters, model behavior and response structure were checked
against the official [Forecast API](https://open-meteo.com/en/docs),
[KNMI API](https://open-meteo.com/en/docs/knmi-api) and
[terms](https://open-meteo.com/en/terms) page sources in
[Open-Meteo's documentation repository](https://github.com/open-meteo/open-meteo-website/tree/fcc4303b71a303d1f385279fb1f6f805afde389a).
Automated tests use deterministic mocked responses. The development
environment returned HTTP 403 when connecting to the API host, so the live
response shape could not be verified in that environment. On 2026-12-13,
the maintainer successfully ran the CLI on Windows for one configured Dutch
household: current conditions and all 48 hourly summary rows were populated,
and all 204 tests passed. This verifies the response parsing and displayed
fields for that request, not the accuracy of predictions, availability of
every additional hourly variable, or all model coverage areas.

For a local noncommercial smoke test, create a temporary config file with
these example coordinates and run the `--all-hours` command above with that
file. Check for the explicit KNMI model, a current estimate, 48 hourly rows
and source attribution.

```toml
[home]
country_code = "NL"
timezone = "Europe/Amsterdam"

[home.coordinates]
latitude = 52.3
longitude = 5.1
```
