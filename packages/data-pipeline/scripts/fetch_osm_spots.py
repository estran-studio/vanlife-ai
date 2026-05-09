"""
Fetch camping-related spots from OpenStreetMap via the Overpass API.

Queries for Quebec:
  - tourism=camp_site        official campgrounds
  - tourism=caravan_site     RV parks
  - leisure=picnic_site      picnic areas (often accessible clearings)
  - highway=rest_area        highway rest areas
  - amenity=parking + access=yes near forests (future)

Output: apps/web/static/data/osm_spots.geojson
"""

import json
import sys
import time

import requests

OVERPASS_URL = "https://overpass-api.de/api/interpreter"

# Quebec bounding box (south, west, north, east)
QUEBEC_BBOX = "44.9,-79.8,62.6,-57.1"

OUTPUT_PATH = "apps/web/static/data/osm_spots.geojson"

# OSM tags we care about and their vanlife relevance label
QUERIES = [
    ("tourism",  "camp_site",    "camp_site"),
    ("tourism",  "caravan_site", "caravan_site"),
    ("leisure",  "picnic_site",  "picnic_site"),
    ("highway",  "rest_area",    "rest_area"),
]


def overpass_query(key: str, value: str, bbox: str) -> list[dict]:
    """Fetch nodes + ways + relations for a given tag in the bbox."""
    q = f"""
[out:json][timeout:60];
(
  node["{key}"="{value}"]({bbox});
  way["{key}"="{value}"]({bbox});
  relation["{key}"="{value}"]({bbox});
);
out center;
"""
    resp = requests.post(OVERPASS_URL, data={"data": q}, timeout=90)
    resp.raise_for_status()
    return resp.json().get("elements", [])


def element_to_latlon(el: dict) -> tuple[float, float] | None:
    if el["type"] == "node":
        return el["lat"], el["lon"]
    elif el["type"] in ("way", "relation"):
        center = el.get("center")
        if center:
            return center["lat"], center["lon"]
    return None


def main():
    features = []
    seen_ids = set()

    for key, value, label in QUERIES:
        print(f"Fetching {key}={value} …", end=" ", flush=True)
        try:
            elements = overpass_query(key, value, QUEBEC_BBOX)
        except Exception as e:
            print(f"ERROR: {e}")
            continue

        count = 0
        for el in elements:
            uid = f"{el['type']}/{el['id']}"
            if uid in seen_ids:
                continue
            seen_ids.add(uid)

            coords = element_to_latlon(el)
            if coords is None:
                continue

            lat, lon = coords
            tags = el.get("tags", {})

            features.append({
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": {
                    "osm_id":   uid,
                    "type":     label,
                    "name":     tags.get("name", ""),
                    "access":   tags.get("access", ""),
                    "operator": tags.get("operator", ""),
                    "fee":      tags.get("fee", ""),
                },
            })
            count += 1

        print(f"{count} spots")
        time.sleep(1)  # be polite to Overpass

    out = {
        "type": "FeatureCollection",
        "properties": {
            "source": "OpenStreetMap via Overpass API",
            "license": "ODbL",
            "region": "Quebec",
            "total": len(features),
        },
        "features": features,
    }

    with open(OUTPUT_PATH, "w") as f:
        json.dump(out, f, separators=(",", ":"), ensure_ascii=False)

    size_kb = len(json.dumps(out)) // 1024
    print(f"\nTotal: {len(features)} spots → {OUTPUT_PATH} ({size_kb} KB)")

    # Summary by type
    from collections import Counter
    counts = Counter(f["properties"]["type"] for f in features)
    for t, n in counts.most_common():
        print(f"  {t}: {n}")


if __name__ == "__main__":
    main()
