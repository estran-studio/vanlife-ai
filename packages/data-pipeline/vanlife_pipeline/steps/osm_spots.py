"""Step: OSM Overpass query for camping-related amenities in the region's bbox.

Currently OPTIONAL — the web app doesn't fetch osm_spots.geojson by default.
Skipped silently if osm.bbox is missing in sources.yaml.
"""
from __future__ import annotations

import json
import time

import requests

from ..region import Region

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OVERPASS_QUERY = """
[out:json][timeout:60];
(
  node[tourism=camp_site]({bbox});
  node[tourism=caravan_site]({bbox});
  node[tourism=picnic_site]({bbox});
  node[highway=rest_area]({bbox});
);
out;
"""


def run(region: Region) -> None:
    if not region.osm_bbox:
        print("  skip — region has no osm.bbox configured")
        return
    bbox = ",".join(str(x) for x in region.osm_bbox)  # south,west,north,east
    query = OVERPASS_QUERY.format(bbox=bbox)
    print(f"  Overpass query in bbox {bbox}")
    t0 = time.time()
    try:
        r = requests.post(OVERPASS_URL, data={"data": query}, timeout=120)
        r.raise_for_status()
    except Exception as exc:
        print(f"  Overpass failed: {exc} — leaving previous output if any")
        return
    elements = r.json().get("elements", [])
    print(f"  {len(elements)} elements in {time.time() - t0:.1f}s")
    feats = []
    for el in elements:
        if "lat" not in el or "lon" not in el:
            continue
        feats.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [el["lon"], el["lat"]]},
                "properties": el.get("tags", {}),
            }
        )
    out = region.web_data_dir / "osm_spots.geojson"
    region.web_data_dir.mkdir(parents=True, exist_ok=True)
    with out.open("w") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f, separators=(",", ":"))
    print(f"  Wrote {out}")
