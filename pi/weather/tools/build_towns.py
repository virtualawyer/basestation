#!/usr/bin/env python3
"""Build towns.json for the weather digest from the node's own offline map, so place
names match the map labels and nothing is downloaded. Reads every zoom-11 tile of the
Protomaps basemap through the local `pmtiles serve` (meshpi-tiles.service) and keeps
the named cities, towns and villages, plus neighbourhoods from the zoom-13 tiles (OSM tags
some beach towns as neighbourhoods). Run on the Pi, then copy the
file into pi/weather/:

    python3 build_towns.py [--url http://127.0.0.1:8081/myarea] [--out towns.json]

Data: OpenStreetMap contributors (ODbL), via the Protomaps basemap.
"""
import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mvt  # noqa: E402

# (zoom to read, kinds kept there): villages appear from zoom 11 and are dropped again at 13;
# neighbourhoods have min_zoom 13. Hamlets and farms are left out.
PASSES = ((11, ("city", "town", "village")), (13, ("neighbourhood",)))
KINDS = tuple(k for _, ks in PASSES for k in ks)


def tile_xy(lon, lat, z):
    n = 2 ** z
    r = math.radians(lat)
    return int((lon + 180) / 360 * n), int((1 - math.asinh(math.tan(r)) / math.pi) / 2 * n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=None, help="default: http://127.0.0.1:8081/<basemap name from tiles.json>")
    ap.add_argument("--tiles-json", default="/srv/local/maps/tiles.json")
    ap.add_argument("--out", default="towns.json")
    a = ap.parse_args()
    with open(a.tiles_json) as fh:
        tj = json.load(fh)
    w, s, e, n = tj["bbox"]
    a.url = a.url or "http://127.0.0.1:8081/" + tj["basemap"].rsplit(".pmtiles", 1)[0]
    seen, towns, fetched = set(), [], 0
    for z, kinds in PASSES:
        x0, y0 = tile_xy(w, n, z)
        x1, y1 = tile_xy(e, s, z)
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                try:
                    data = urllib.request.urlopen(f"{a.url}/{z}/{x}/{y}.mvt", timeout=10).read()
                except urllib.error.HTTPError:
                    continue
                if not data:
                    continue
                fetched += 1
                for lon, lat, p in mvt.points(data, "places", z, x, y):
                    name, kind = p.get("name"), p.get("kind_detail")
                    if p.get("kind") not in ("locality", "neighbourhood") or kind not in kinds or not name:
                        continue
                    key = (name, round(lat, 3), round(lon, 3))
                    if key in seen:
                        continue
                    seen.add(key)
                    towns.append([name, round(lat, 5), round(lon, 5), kind, int(p.get("population") or 0)])
    towns.sort(key=lambda t: (t[1], t[2]))
    doc = {"source": "OpenStreetMap contributors (ODbL), via the Protomaps basemap on this node",
           "built": time.strftime("%Y-%m-%d"), "bbox": [w, s, e, n], "zooms": [z for z, _ in PASSES],
           "fields": ["name", "lat", "lon", "kind", "population"], "towns": towns}
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, separators=(",", ":"))
    by = {k: sum(1 for t in towns if t[3] == k) for k in KINDS}
    print(f"{len(towns)} places from {fetched} tiles: {by} -> {a.out} ({os.path.getsize(a.out)} bytes)")


if __name__ == "__main__":
    main()
