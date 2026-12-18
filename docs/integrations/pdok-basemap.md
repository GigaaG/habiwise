# PDOK base map (BRT Achtergrondkaart)

One small shared capability draws the map behind the **Weer** radar and the
**Onderweg** route: land and water, the built-up area, railways, motorways and main
roads, motorway numbers, place names and the names of the big lakes and seas. It is
restrained on purpose, so rain and traffic stay the focus. The studio only draws data
from the local snapshot; nothing is requested from PDOK by the page.

## Source

[BRT Achtergrondkaart](https://www.pdok.nl/introductie/-/article/basisregistratie-topografie-achtergrondkaarten-brt-a-)
(Kadaster, derived from the BRT/TOP10NL with BAG street names), served by PDOK. No
account or key. Checked on 2026-12-18 from the service documents:

| Option | Result |
| --- | --- |
| **OGC API Tiles, vector (Mapbox vector tiles, `NetherlandsRDNewQuad`)** | **Used.** Levels 0 to 12, 256-pixel tiles in the Dutch RD grid (EPSG:28992), 100 to 170 KB per tile at the levels used, gzip-compressed. Layers for water, land, built-up area, woods, railways, road classes, place names, lake names and A-road numbers. The studio restyles it (dark, subtle) and draws it offline as SVG. |
| WMTS raster (`standaard`, `grijs`, `pastel`, `water`, `labels`; RD, UTM 31N and Web Mercator) | Not used. PNG tiles with PDOK's own colours and labels: they cannot be restyled for the dark studio, labels would be scaled with the picture and the page would need images. |
| Other vector projections (`EuropeanETRS89_LAEAQuad`, `WebMercatorQuad`) | Not needed: RD is native and converted to WGS84 with the RDNAP approximation formulas (about a metre). |

**Licence and attribution:** open data, listed as CC BY 4.0 in the national data
catalogue; the Nationaal Georegister record requires naming the source. The
studio shows *Kaartgegevens: Kadaster (BRT), via PDOK* beside both maps. PDOK
publishes no rate limit for these services; Habiwise keeps to the fair-use rules in
AGENTS.md anyway (below).

## How it works

- **Backend only.** `mvt.py` decodes the tiles (standard library, bounded and
  defensive), `pdok_brt.py` is the one adapter, `basemap.py` is the provider-neutral
  model: a viewport in km east and north of an origin, shapes and labels in latitude
  and longitude, composed into clipped, simplified JSON. The frontend draws that JSON.
- **Alignment.** Every vertex goes RD → WGS84 → the same local plane that places the
  KNMI radar cells and the route points, so raster, map, route and markers share one
  coordinate system. Nothing is ever stretched to fit: the radar square and the route
  panel are drawn with one scale. A test places a feature at a known position and
  checks where it lands.
- **Land, sea and holes.** In the BRT tiles the `nederland` layer is an *underlay*
  ("onderlegger"): one polygon that fills the whole tile, sea included, so it is only
  the land backdrop. The seas come from `waterdeelvlak` (`zee`, and `droogvallend` for
  tidal flats), lakes and rivers from the same layer (`meer, plas`, `waterloop`). Those
  polygons carry holes (islands, sandbanks); the composed map keeps each polygon as an
  outer ring plus its holes and the studio draws it as one even-odd path, so islands
  stay land. Map schema 2 introduced this: a stored map of an older schema is rebuilt
  from the cached tiles on the next refresh, without downloading anything.
- **Different views.** Weer: the radar square (radius 40 km by default), centred on the
  household. Onderweg: exactly what the 640 × 760 route panel can show for the routes
  and their alternatives. The zoom level is the most detailed one that needs at most 16
  tiles (level 5 for the radar, level 4 or 5 for a long route).
- **Request budget.** One request per missing tile, sequential, no retries, stopping at
  the first failure. Tiles are kept in `prototypes/morning-studio/data/basemap/`
  (Git-ignored) and valid for **30 days**; the composed map is stored in the snapshot and
  reused for 30 days. So the five-minute radar refresh, traffic refreshes, scene
  rotation and animation never contact PDOK. Typical first run: about 16 tiles
  (roughly 2 MB) for the radar, a few more only if the route lies outside them.
- **Only on an explicit refresh.** Tiles are fetched during `--refresh-radar` and
  `--refresh-commute`, never by a run without a refresh flag, and a failure leaves the
  radar or the route valid, without a map, with the reason on the command line.
- **Privacy.** The snapshot holds kilometres relative to an origin, no coordinates.
  PDOK does learn which tiles were requested, hence roughly where you live and travel;
  the tile files and snapshot stay on your computer.

## HERE route geometry on this map

HERE's [Platform Terms](https://www.here.com/en-gb/terms/here-platform-terms)
(effective 14 November 2026, read on 2026-12-18) grant the right to "layer non-HERE
content (i.e., Your Content and/or third-party content) with HERE Content or Results
for display purposes", provided correct attribution of the HERE and the non-HERE
content is given. The route panel therefore says *Route: © HERE* next to the PDOK
credit. The older Acceptable Use Policy (June 2018) only discusses layering third-party
content on top of HERE map content. This reading is the text of the terms, not a
legal opinion, and your own subscription may add terms. **If you are not comfortable
with it, set `base_map = false` in `commute.local.toml`:** the route is then drawn as
before, on a grid, and no HERE-related map request is ever made. Native MapKit use
remains a separate open question (see the [commute guide](../commute.md#map-display)).

## Limitations

- BRT has no N-road numbers; motorway numbers (A) are shown. Regional roads are not
  drawn at these zoom levels.
- Only places and lakes the tile set names at that level appear (towns from about 10,000
  inhabitants, the larger villages in small views). Add your own names for the radar map
  with `[[places]]` in `radar.local.toml`.
- The tile set covers the Netherlands. The underlay draws neighbouring countries as
  land, without their own detail, and a view outside the RD grid has no map.
- The first run after an upgrade needs network access to `api.pdok.nl`.

## Windows smoke test

See the [radar guide](knmi-radar.md#windows-smoke-test); the map is fetched as part of
step 5 and reported as `Map: N tile request(s) to PDOK, cached for 30 days.` A second
run prints no map line and makes no PDOK request. To see the map reused, delete nothing:
`prototypes\morning-studio\data\basemap` holds the tiles.
