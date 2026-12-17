"""Task 028A: disposable, read-only analysis of an NDW "Actueel beeld" snapshot.

Offline only: it never touches the network. Download once by hand and pass paths:

    curl -sS -o ab.xml.gz https://opendata.ndw.nu/actueel_beeld.xml.gz   # ~225 KB
    python scripts/ndw_discovery.py ab.xml.gz [--vild VILD6.14.A.dbf] \
        [--bbox MIN_LON,MIN_LAT,MAX_LON,MAX_LAT]

Prints aggregate statistics and, with --vild, whether a road number could be
resolved from the AlertC location codes. Standard library only; not a
production adapter.
"""

from __future__ import annotations

import argparse
import collections
import gzip
import struct
import xml.etree.ElementTree as ET

S = "{http://datex2.eu/schema/3/situation}"
C = "{http://datex2.eu/schema/3/common}"
L = "{http://datex2.eu/schema/3/locationReferencing}"
XSI = "{http://www.w3.org/2001/XMLSchema-instance}type"


def read_dbf(path: str) -> dict[str, dict[str, str]]:
    """Read the VILD location table (dBASE III) into {LOC_NR: row}."""
    data = open(path, "rb").read()
    count = struct.unpack("<I", data[4:8])[0]
    header_len, record_len = struct.unpack("<HH", data[8:12])
    fields, off = [], 32
    while data[off] != 13:
        fields.append((data[off : off + 11].split(b"\0")[0].decode(), data[off + 16]))
        off += 32
    table = {}
    for i in range(count):
        rec = data[header_len + i * record_len : header_len + (i + 1) * record_len][1:]
        pos, row = 0, {}
        for name, width in fields:
            row[name] = rec[pos : pos + width].decode("latin1").strip()
            pos += width
        table[row["LOC_NR"]] = row
    return table


def coordinates(rec: ET.Element) -> list[tuple[float, float]]:
    pts = [
        (
            float(e.findtext(L + "latitude") or "nan"),
            float(e.findtext(L + "longitude") or "nan"),
        )
        for e in rec.iter(L + "pointCoordinates")
    ]
    for e in rec.iter(L + "posList"):
        v = [float(x) for x in (e.text or "").split()]
        pts += list(zip(v[0::2], v[1::2], strict=False))
    return pts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("feed")
    ap.add_argument("--vild")
    ap.add_argument("--bbox", help="minLon,minLat,maxLon,maxLat")
    args = ap.parse_args()
    root = ET.parse(
        gzip.open(args.feed) if args.feed.endswith(".gz") else args.feed
    ).getroot()
    vild = read_dbf(args.vild) if args.vild else {}
    box = [float(x) for x in args.bbox.split(",")] if args.bbox else None

    print("published", root[0].findtext(C + "publicationTime"))
    recs = list(root.iter(S + "situationRecord"))
    print("situations", len(list(root.iter(S + "situation"))), "records", len(recs))
    print("types", collections.Counter(r.get(XSI) for r in recs).most_common())
    if vild:
        resolved: collections.Counter[tuple[str | None, bool]] = collections.Counter()
        for r in recs:
            codes = [e.text for e in r.iter(L + "specificLocation")]
            found = {
                vild[c]["ROADNUMBER"]
                for c in codes
                if c in vild and vild[c]["ROADNUMBER"]
            }
            resolved[(r.get(XSI), bool(found))] += 1
        print("road number resolved via VILD (type, found):", sorted(resolved.items()))
    if box:
        inside: collections.Counter[str | None] = collections.Counter()
        for r in recs:
            if any(
                box[0] <= lon <= box[2] and box[1] <= lat <= box[3]
                for lat, lon in coordinates(r)
            ):
                inside[r.get(XSI)] += 1
        print("inside bbox", sum(inside.values()), inside.most_common())


if __name__ == "__main__":
    main()
