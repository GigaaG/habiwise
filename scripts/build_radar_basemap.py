"""Build the small public-domain base map shipped for the Morning Studio radar.

Reads three Natural Earth 1:10m GeoJSON files (land, lakes, populated places;
public domain, https://www.naturalearthdata.com/about/terms-of-use/), clips them
to the KNMI radar grid's bounding box and writes `src/habiwise/data/basemap_nl.json`.
Run it only to regenerate that file; Habiwise itself never needs the source files.

    python scripts/build_radar_basemap.py LAND.geojson LAKES.geojson PLACES.geojson
"""

import json
import sys
from pathlib import Path

from habiwise.radar_basemap import clip_ring, simplify

# Bounding box of the KNMI radar grids (west, south, east, north), degrees.
WEST, SOUTH, EAST, NORTH = 0.0, 48.9, 10.86, 55.97
TOLERANCE = 0.003  # degrees, about 300 m: the base map is context, not survey data
MIN_PLACE_POPULATION = 10_000
OUTPUT = Path(__file__).resolve().parents[1] / "src/habiwise/data/basemap_nl.json"

Ring = list[tuple[float, float]]


def rings_of(geometry: dict) -> list[Ring]:
    polygons = (
        [geometry["coordinates"]]
        if geometry["type"] == "Polygon"
        else geometry["coordinates"]
    )
    # The outer ring only: holes (inland seas) come from the lakes file.
    return [[(x, y) for x, y in polygon[0]] for polygon in polygons]


def shapes(path: str, *, named: tuple[str, ...] = ()) -> list[list[list[float]]]:
    out = []
    for feature in json.load(open(path, encoding="utf-8"))["features"]:
        if named and feature["properties"].get("name") not in named:
            continue
        for ring in rings_of(feature["geometry"]):
            if not any(WEST <= x <= EAST and SOUTH <= y <= NORTH for x, y in ring):
                continue
            kept = simplify(clip_ring(ring, WEST, SOUTH, EAST, NORTH), TOLERANCE)
            if len(kept) >= 4:
                out.append([[round(x, 4), round(y, 4)] for x, y in kept])
    return out


def main(land: str, lakes: str, places: str) -> None:
    towns = []
    for feature in json.load(open(places, encoding="utf-8"))["features"]:
        p = feature["properties"]
        lon, lat = feature["geometry"]["coordinates"]
        if (
            WEST <= lon <= EAST
            and SOUTH <= lat <= NORTH
            and p["pop_max"] >= MIN_PLACE_POPULATION
        ):
            towns.append(
                {
                    "name": p["name"],
                    "lat": round(lat, 4),
                    "lon": round(lon, 4),
                    "population": p["pop_max"],
                }
            )
    towns.sort(key=lambda t: -t["population"])
    document = {
        "source": "Natural Earth 1:10m land, lakes and populated places (public domain)",
        "land": shapes(land),
        "lakes": shapes(lakes, named=("IJsselmeer", "Lauwerszee")),
        "places": towns,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(document, separators=(",", ":")) + "\n", "utf-8")
    print(f"{OUTPUT}: {OUTPUT.stat().st_size} bytes, {len(towns)} places")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
