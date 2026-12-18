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

- KNMI's dataset page calls all 25 steps (+0 to +120 min) a *forecast*,
  initiated with the real-time RTCOR-5m accumulation. Image 1 (valid time =
  file time T0) is therefore shown as the radar-derived **analysis** ("Radar:
  analyse nu"), not as a measurement; images 2 to 25 are **forecasts**. The
  documented accumulation interval of step 0 is not stated by KNMI and is not
  independently verified.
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
- Attribution in the studio: **Bron: KNMI** and *Kaartgegevens: Kadaster (BRT), via PDOK* under the radar; the licence (CC BY 4.0), the dataset and the modifications (converted to mm/h, resampled, not endorsed by KNMI) are in **Bronnen & licenties** in the settings sheet.

## Windows smoke test

Run this in PowerShell from your existing worktree. It makes at most three KNMI
requests, plus at most 16 PDOK tile downloads the first time (about 2 MB, no key,
cached for 30 days in `prototypes\morning-studio\data\basemap`); your private files and caches stay as they are
(`*.local.*` and `data\*.local.*` are Git-ignored and survive the checkout).

```powershell
# 1. Go to the worktree and update to the candidate commit (replace <SHA> with the
#    commit named in the pull request). Stop if git status shows tracked changes.
cd C:\DEV\habiwise-task028-smoke
git status --short
git fetch origin claude/project-thread-e9i7ta
git checkout --detach <SHA>

# 2. Get a key (once): register at https://developer.dataplatform.knmi.nl, log in,
#    open "API Catalogue", choose "Open Data API" and request a key. It is a
#    different key from your EDR and Notification keys.
#    Add one line to your existing credential file without replacing the others;
#    notepad opens it, paste the line at the end, save and close:
#       HABIWISE_KNMI_OPEN_DATA_API_KEY=<your key>
$env:HABIWISE_CREDENTIALS_FILE = "$env:USERPROFILE\.habiwise\.local.env"
notepad $env:HABIWISE_CREDENTIALS_FILE

# 3. Install the dependencies; the radar needs h5py, which is part of the dev group.
uv sync --locked
uv run --locked python -c "import h5py; print('h5py', h5py.__version__)"

# 4. Configure the radar (copy the example, then edit radius and places).
Copy-Item radar.example.toml radar.local.toml
notepad radar.local.toml

# 5. One refresh. Expect: "Radar: 25 steps from RAD_NL25_RAC_FM_<time>.h5, 3 request(s)."
#    and "Map: N tile request(s) to PDOK, cached for 30 days." (N up to 16).
uv run --locked python -m habiwise.morning_studio household.local.toml --radar radar.local.toml --refresh-radar

# 6. Immediately again. Expect no request ("requested less than 5 minutes ago")
#    and no map request.
uv run --locked python -m habiwise.morning_studio household.local.toml --radar radar.local.toml --refresh-radar

# 7. Open the Weer scene in Edge.
Start-Process msedge "file:///C:/DEV/habiwise-task028-smoke/prototypes/morning-studio/index.html?scene=weather"

# 8. Onderweg on the same map: one commute refresh (HERE requests as before; tiles
#    cached in step 5 are reused; only tiles outside them are downloaded).
uv run --locked python -m habiwise.morning_studio household.local.toml --radar radar.local.toml --commute commute.local.toml --refresh-commute
Start-Process msedge "file:///C:/DEV/habiwise-task028-smoke/prototypes/morning-studio/index.html?scene=mobility"
```

Add `--commute commute.local.toml --news news.local.toml` (without any refresh flag)
if you want those screens to keep reading your stored results; stored Zonneplan,
weather, commute and news data are kept either way.

What to check:

- The statement, the chart and the map agree with a weather app or radar site of
  your choice at the same moment (dry, light, heavy; "over N minuten").
- The home marker is at your household and the place names are in the right
  directions and distances; the 10 km scale bar fits.
- The first frame reads *Radar, analyse* with its time, the following frames read
  *Verwachting* with minutes ahead; the animation loops calmly and pauses with
  Enter; with reduced motion in Windows it shows one still frame.
- Arrow keys reach the radar card; nothing overlaps at 1920 × 1080.
- After more than 15 minutes without a refresh the radar shows *Verouderd* and the
  statement says the advice is outdated; the studio never asks KNMI for anything.
- Onderweg: the route follows the real motorways on the map, alternatives are
  dotted, the attribution reads *Route: © HERE · Kaartgegevens: Kadaster (BRT),
  via PDOK*. Add `base_map = false` to `commute.local.toml` to go back to the
  route-only drawing.
- Say what looks wrong: values, time zone of the labels, map offset, readability.

## Freshness and honesty

Data is *real* up to 15 minutes after the analysis time, then *stale* (until the
last forecast step has passed), then expired. A stale or missing result gives no
advice. Advice is valid for 10 minutes; the studio computes minutes from absolute
times. A missing step is never turned into dry weather: the statement then says
only what the complete steps support ("Droog tot minstens 09:20.") or that it is
incomplete. Observed and forecast frames are labelled separately.

## Map

The map behind the radar is the shared [PDOK base map](pdok-basemap.md) (BRT
Achtergrondkaart), centred on the household with the home marker on top, north up. It
is cut to exactly the radar square and drawn with the same scale and the same local
plane as the radar cells, so rain lines up with coastline, lakes and roads. The snapshot
only holds positions in km east and north of the household, never coordinates or the
address. Frames and map are cached locally in the snapshot; the CSP forbids network use.
The map is fetched during `--refresh-radar` when it is missing or older than 30 days.

## Limitations

- No observed frames of the past hour (only the analysis step); no archive.
- Place names are those PDOK names at that map level plus your `[[places]]`; small
  villages may be missing (issue #88).
- Needs `h5py` (optional extra `radar`, included in the dev group). Wheels exist for
  Windows, 64-bit Linux (including 64-bit Raspberry Pi OS) and macOS, not for 32-bit
  Raspberry Pi OS.
- Nearest-cell sampling can differ from a neighbourhood average at cell edges.
