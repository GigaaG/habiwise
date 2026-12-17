# KNMI rain radar and two-hour precipitation

Morning Studio's **Weer** scene shows real, local precipitation: the radar-derived
intensity at your household now, a two-hour forecast, a practical statement
("Over 20 minuten regen.") and a regional radar map with calm animation. It is
early: verified offline and once against a real KNMI file, not yet smoke-tested
by the maintainer.

## Source choice

| Option | Result |
| --- | --- |
| **Open Data API, `radar_forecast` 2.0** | **Used.** One HDF5 file of about 383 KB holds the current analysis and 24 forecast steps (+0 to +120 min, 5-minute precipitation sums, 1 km grid, 700 × 765 km), updated every 5 minutes. CC BY 4.0. |
| Open Data API, `nl_rdr_data_rtcor_5m` 1.0 | Not used. Observations only, one file per 5 minutes: the past hour would need 12 downloads. Image 1 of `radar_forecast` is initialised from this product. |
| WMS | Not used. Images only (no numeric values, and values are never inferred from colours); anonymous, shared quota of 1 request per second per IP. |
| Dataset Content API, EDR | Not usable: upload-only, and EDR has no radar. |

One refresh costs three requests: one file listing (`maxKeys=1`, newest first), one
temporary download URL and one download from storage. If the newest file name is
unchanged, only the listing is requested. There is one file for all 25 steps, not
25 requests.

### Verified facts

Checked on a real file on 2026-12-17 (one listing, one download, with KNMI's
published anonymous key):

- File name `RAD_NL25_RAC_FM_<yyyymmddHHMM>.h5` (UTC); each image carries
  `image_datetime_valid`, `image_geo_parameter = PRECIP_[MM]` and the calibration
  `GEO = 0.01 * PV` (65534 missing, 65535 outside the image); `image_data` is
  `uint16` (765 × 700).
- Projection: polar stereographic (`+proj=stere +lat_0=90 +lon_0=0 +lat_ts=60`,
  ellipsoid a = 6378137, b = 6356752, km). The implementation matches pyproj to
  1e-10 km and the published product corners.
- mm per 5 minutes × 12 = mm/h, shown with explicit units.

### Assumptions (verify in the smoke test)

- Image 1 (valid time = file time T0) is treated as the latest radar-derived
  **observation**; images 2 to 25 are **forecasts**. The documented
  accumulation semantics of step 0 are not independently verified.
- The household value is the grid cell that contains the household (no
  averaging). Map classes use fixed thresholds on the numeric values
  (0.1, 0.5, 1, 2.5, 5, 7.5, 10, 20, 50 mm/h).
- The statement counts 0.1 mm/h or more as wet; light < 2.5, moderate < 7.5, then heavy.

## Credentials: a new key is needed

The Open Data API needs its **own registered API key**. Your EDR and Notification
keys do not authorise it. Register at the KNMI Developer Portal, request a key for
the *Open Data API* and add it to your existing private credential file
(`$env:USERPROFILE\.habiwise\.local.env`):

```text
HABIWISE_KNMI_OPEN_DATA_API_KEY=<your key>
```

The registered key allows 200 requests per second and 1000 per hour; Habiwise uses
three requests per refresh. The key is never printed, logged or stored in the
snapshot.

## Configuration

Copy [`radar.example.toml`](../../radar.example.toml) to `radar.local.toml`:
`provider = "knmi"`, `radius_km` (10 to 60, default 40) and optional
`[[places]]` (name, latitude, longitude; at most 30). Location comes from your
[Home Profile](../configuration.md#home-profile); the household must be inside the
product's grid.

## Usage and fair use

```powershell
uv sync --locked
uv run --locked python -m habiwise.morning_studio household.local.toml --radar radar.local.toml --refresh-radar
```

- `--radar FILE` alone makes no request; it re-evaluates the stored result.
- `--refresh-radar` makes at most the three requests above, and none when the
  previous attempt (successful or not) was less than **5 minutes** ago, the
  publication interval. There are no retries and no background polling; the studio
  never calls KNMI. Run the command again (for example from a scheduler you
  maintain) to keep the data fresh.
- Redirects are refused, the file is capped at 8 MiB, and requests send a
  descriptive User-Agent.
- Attribution is shown in the studio: **Bron: KNMI**, derived and not endorsed by KNMI.

## Freshness and honesty

Data is *real* up to 15 minutes after the analysis time, then *stale* (until the
last forecast step has passed), then expired. A stale or missing result gives no
advice. Advice is valid for 10 minutes; the studio computes minutes from absolute
times. A missing step is never turned into dry weather: the statement then says
only what the complete steps support ("Droog tot minstens 09:20.") or that it is
incomplete. Observed and forecast frames are labelled separately.

## Map

The map is centred on the household (a subtle marker), north up, with land and the
IJsselmeer and Lauwersmeer from Natural Earth (public domain) in
`src/habiwise/data/basemap_nl.json` (about 32 KB, rebuilt by
`scripts/build_radar_basemap.py`). The snapshot only holds positions in km east and
north of the household, never coordinates or the address. Frames are cached
locally in the snapshot; the CSP forbids network use.

## Limitations

- No observed frames of the past hour (only the analysis step); no archive.
- Place names come from Natural Earth towns of 10,000 inhabitants or more and your
  `[[places]]`; there is no nationwide village gazetteer. Markermeer is shown as land.
- Needs `h5py` (optional extra `radar`, included in the dev group). Wheels exist for
  Windows, 64-bit Linux (including 64-bit Raspberry Pi OS) and macOS, not for 32-bit
  Raspberry Pi OS.
- Nearest-cell sampling can differ from a neighbourhood average at cell edges.
