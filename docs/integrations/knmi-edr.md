# KNMI weather observations

Read actual station measurements on demand through the KNMI Environmental
Data Retrieval (EDR) API. The adapter uses the
`10-minute-in-situ-meteorological-observations` collection. Each command makes
one HTTPS request. Listing stations and querying measurements are separate
operations, and both work without a Home Profile. The measurement request
sends the selected station ID, parameter IDs and UTC window.

## Configuration and CLI

Set `HABIWISE_KNMI_EDR_API_KEY` in the local environment used to launch
Habiwise. Use an EDR API key from the KNMI Data Platform. The HTTPS request
uses the key directly in the Authorization header. Keep the key out of TOML
files and shell transcripts. [KNMI EDR API](https://developer.dataplatform.knmi.nl/edr-api)
· [KNMI fair use](https://developer.dataplatform.knmi.nl/fair-use)

```sh
uv run --locked python -m habiwise.weather_observations_cli --list-stations
uv run --locked python -m habiwise.weather_observations_cli --station <location-id> --hours 2
uv run --locked python -m habiwise.weather_observations_cli --station <location-id> --parameters ta,ff
```

Replace `<location-id>` with the exact ID returned by the catalogue.
The default window is the last two hours. The CLI accepts whole hours from
1 through 24 and defaults to `ta,dd,ff,gff`. The catalogue shows each
station's provider ID, name, WGS84 latitude and longitude, classification
and available elevation. A station-specific `parameter-name` list, when
reported, supplies any supported quantities it identifies unambiguously.
Country, region and station-specific reporting cadence remain unknown.
The ten-minute collection cadence describes publication frequency.

Measurement output includes the selected station ID, returned coordinates
when available, the UTC retrieval and valid times, units, aggregation,
known duration, quality and any recognized companion flags. A row is
printed for each returned value, including explicit nulls. The CLI lists
requested parameters omitted by KNMI separately. A request can return no
values for a station and window. The CLI labels the latest populated
measurement stale when its age exceeds 30 minutes at retrieval. Older
values within the window keep their timestamps. The adapter rejects
future or out-of-window timestamps.

The CLI exits with status 2 for invalid arguments or local configuration
and 1 for provider errors. It uses a ten-second socket timeout and a
2 MiB response limit. Redirects fail, and the CLI issues no retries.
For rate limits it displays a usable `Retry-After` delay or UTC date
when supplied. [KNMI OpenAPI](https://api.dataplatform.knmi.nl/edr/v1/openapi.json)

## Parameters and semantics

The adapter checks each returned parameter's observed quantity and unit.
Additional selectable IDs are conditional on what the station returns
and whether the response metadata confirms the mapping.

| CLI parameter ID | Quantity | Canonical unit |
| --- | --- | --- |
| `ta` | Air temperature | °C |
| `dd` | Wind direction | ° |
| `ff` | Wind speed | km/h |
| `gff` | Wind gust speed | km/h |
| `rh` | Relative humidity | % |
| `td` | Dew point | °C |
| `p0`, `pp` | Surface or mean sea-level pressure, classified by the reported observed property | hPa |
| `rg` | Precipitation intensity | mm/h |
| `R1H` | Preceding one-hour precipitation amount, when declared as such | mm |
| `qg` | Global horizontal irradiance, when reported as power per area | W/m² |

Wind in m/s is multiplied by 3.6. The adapter takes aggregation and
duration from `measurementType`. A negative duration identifies the
interval ending at the reported valid time. The captured KNMI response
reports a preceding one-minute mean for `ta`, a preceding ten-minute
mean for `dd` and `ff`, and a preceding ten-minute maximum for `gff`.
When timing metadata is unavailable the corresponding fields remain
unknown. Precipitation rates and rolling sums retain their individual
units and meanings. Irradiance accepts power per area. Cumulative
precipitation, radiation energy and energy-to-power conversion are
outside the supported mappings.

Null measurements carry missing quality, and numeric measurements carry
unknown quality. The available KNMI sample contains no quality flags.
An explicitly grouped CoverageJSON `_q` companion declared as a quality
flag can retain its original aligned values, with no KNMI code-to-quality
mapping established. Official status is station classification.
[CoverageJSON standard](https://docs.ogc.org/cs/21-069r2/21-069r2.html)
· [ECA&D example of grouped quality flags](https://github.com/ECA-D/ecad_demo_ogc_edr_api/blob/e427e66526fcaa16b216c897c1768d9a4a296c1c/1_nonblended_api_discovery.ipynb)

## Sources and validation

The current KNMI CoverageJSON structure and the four default parameter
definitions were checked against a public capture. Independent trimmed KNMI
captures corroborate location IDs, ranges and omitted station parameters.
The GeoJSON parser follows the EDR locations contract and a published
reconstruction of KNMI station catalogue records. Automated tests use
fictional records and a fake key. [KNMI CoverageJSON capture](https://github.com/boodschapjesalert/KiteSurf/blob/414c9df9ff19b491a8a2b9a80afd8870d6954bdd/test/fixtures/knmi-waarnemingen-hoekvanholland.json)
· [Captured range structure](https://github.com/earthobservations/wetterdienst/blob/0647289dd22ed617e6e8eeff51b4eb770b6d454a/tests/provider/knmi/observation/edr_stub.py)
· [Station catalogue evidence](https://github.com/earthobservations/wetterdienst/blob/0647289dd22ed617e6e8eeff51b4eb770b6d454a/tests/provider/knmi/observation/catalogue.py)
· [OGC API – EDR](https://docs.ogc.org/is/19-086r9/19-086r9.html)

The development proxy returned HTTP 403 for all three KNMI hosts. Direct
verification of KNMI's OpenAPI, fair-use terms, dataset documentation and
authenticated responses is pending. In particular, live validation still
needs to confirm the optional parameters and their exact metadata, any
quality flags, and catalogue completeness. To validate locally, list
stations, choose an ID returned by the catalogue and run the two commands
above. For a station with the appropriate sensors, repeat with
`--parameters rh,td,p0,pp,rg,R1H,qg` and check the returned definitions
against the dataset documentation. Use the dataset page for current
license and attribution terms; the CLI attributes data to KNMI and
displays normalized units and UTC timestamps.
[Swagger UI](https://api.dataplatform.knmi.nl/edr/v1/docs)
· [KNMI dataset](https://dataplatform.knmi.nl/dataset/10-minute-in-situ-meteorological-observations-1-0)
· [KNMI dataset variable reference](https://dataplatform.knmi.nl/dataset/docs/10-minute-in-situ-meteorological-observations-1-0)
