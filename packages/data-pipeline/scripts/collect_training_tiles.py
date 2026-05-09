"""
Collect satellite tiles for classifier training.

Positives (label=1):
  - iOverlander "Wild Camping" + "Informal Campsite" + "Established Campground"
  - OSM tourism=camp_site + leisure=picnic_site

Negatives (label=0):
  - Random points sampled from road_zones_free, at least 300m from any known spot
  - These are "not a camping spot" examples (forest, field, road, water, etc.)

Output:
  packages/data-pipeline/training/tiles/pos/*.png
  packages/data-pipeline/training/tiles/neg/*.png
  packages/data-pipeline/training/manifest.json

Usage:
  python collect_training_tiles.py [--zoom 17] [--neg-count 500] [--provider esri]
"""

import argparse
import hashlib
import json
import math
import os
import random
import sys
import time

import requests
from PIL import Image
from shapely.geometry import Point, shape
from shapely.prepared import prep

sys.path.insert(0, os.path.dirname(__file__))
from providers import PROVIDERS

IOVERLANDER_PATH = "data-pipeline/output/ioverlander_laurentides.json"
OSM_PATH         = "apps/web/static/data/osm_spots.geojson"
ZONES_PATH       = "apps/web/static/data/road_zones_free.geojson"
TRAINING_DIR     = "packages/data-pipeline/training"
MANIFEST_PATH    = f"{TRAINING_DIR}/manifest.json"

# iOverlander types to use as positive examples
IOVER_POSITIVE_TYPES = {"Wild Camping", "Informal Campsite", "Established Campground"}
# OSM types to use as positive examples
OSM_POSITIVE_TYPES   = {"camp_site", "picnic_site"}

os.makedirs(f"{TRAINING_DIR}/tiles/pos", exist_ok=True)
os.makedirs(f"{TRAINING_DIR}/tiles/neg", exist_ok=True)


# ---------------------------------------------------------------------------
# Tile math
# ---------------------------------------------------------------------------

def deg2tile(lat, lon, zoom):
    lat_r = math.radians(lat)
    n = 2 ** zoom
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n)
    return x, y


def tile_center(x, y, zoom):
    n = 2 ** zoom
    def _lat(yi):
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * yi / n))))
    return _lat(y + 0.5), (x + 0.5) / n * 360.0 - 180.0


# ---------------------------------------------------------------------------
# Tile fetching with disk cache
# ---------------------------------------------------------------------------

_CACHE_DIR = "/tmp/vanlife_tile_cache"
os.makedirs(_CACHE_DIR, exist_ok=True)


def _cache_path(provider_name, x, y, z):
    key = f"{provider_name}_{z}_{x}_{y}"
    return os.path.join(_CACHE_DIR, hashlib.md5(key.encode()).hexdigest() + ".png")


def fetch_tile(provider, x, y, z) -> Image.Image | None:
    path = _cache_path(provider.name, x, y, z)
    if os.path.exists(path):
        return Image.open(path).convert("RGB")
    try:
        img = provider.get_tile(x, y, z)
        img = img.convert("RGB")
        img.save(path)
        return img
    except Exception as e:
        print(f"    fetch error: {e}")
        return None


# ---------------------------------------------------------------------------
# Load known spots
# ---------------------------------------------------------------------------

def load_positive_spots() -> list[tuple[float, float, str]]:
    """Returns list of (lat, lon, source_label)."""
    spots = []

    # iOverlander
    try:
        with open(IOVERLANDER_PATH) as f:
            iover = json.load(f)
        for s in iover["spots"]:
            if s["type"] in IOVER_POSITIVE_TYPES:
                lat, lon = s["coords"]
                spots.append((lat, lon, f"iover_{s['type'].replace(' ', '_')}"))
        print(f"  iOverlander positives: {len(spots)}")
    except FileNotFoundError:
        print(f"  iOverlander not found at {IOVERLANDER_PATH}, skipping")

    # OSM
    try:
        with open(OSM_PATH) as f:
            osm = json.load(f)
        n_before = len(spots)
        for feat in osm["features"]:
            if feat["properties"]["type"] in OSM_POSITIVE_TYPES:
                lon, lat = feat["geometry"]["coordinates"]
                spots.append((lat, lon, "osm_" + feat["properties"]["type"]))
        print(f"  OSM positives: {len(spots) - n_before}")
    except FileNotFoundError:
        print(f"  OSM not found at {OSM_PATH}, skipping")

    return spots


# ---------------------------------------------------------------------------
# Negative sampling
# ---------------------------------------------------------------------------

def sample_negatives(
    zone_geom,
    positive_coords: list[tuple[float, float]],
    count: int,
    seed: int,
) -> list[tuple[float, float]]:
    """
    Sample random points in zone_geom that are at least 0.003° (~300m) from
    any known positive spot.
    """
    zone_prep = prep(zone_geom)
    rng = random.Random(seed)

    pos_set = {(round(lat, 3), round(lon, 3)) for lat, lon in positive_coords}

    if zone_geom.geom_type == "MultiPolygon":
        polys = list(zone_geom.geoms)
    else:
        polys = [zone_geom]

    areas  = [p.area for p in polys]
    total  = sum(areas)
    weights = [a / total for a in areas]

    negatives = []
    attempts  = 0
    max_attempts = count * 200

    while len(negatives) < count and attempts < max_attempts:
        attempts += 1
        r = rng.random()
        cumulative = 0.0
        chosen = polys[-1]
        for poly, w in zip(polys, weights):
            cumulative += w
            if r <= cumulative:
                chosen = poly
                break

        minx, miny, maxx, maxy = chosen.bounds
        lon = rng.uniform(minx, maxx)
        lat = rng.uniform(miny, maxy)

        if not chosen.contains(Point(lon, lat)):
            continue

        # Check distance from known positives (grid approximation)
        near = any(
            abs(lat - pl) < 0.003 and abs(lon - plon) < 0.003
            for pl, plon in pos_set
        )
        if near:
            continue

        negatives.append((lat, lon))

    print(f"  Sampled {len(negatives)} negatives ({attempts} attempts)")
    return negatives


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Collect training tiles")
    parser.add_argument("--provider",  default="esri", choices=list(PROVIDERS.keys()))
    parser.add_argument("--zoom",      type=int,   default=17)
    parser.add_argument("--neg-count", type=int,   default=500,
                        help="Number of negative examples to generate")
    parser.add_argument("--seed",      type=int,   default=42)
    parser.add_argument("--max-pos",   type=int,   default=None,
                        help="Cap positive examples (default: all)")
    args = parser.parse_args()

    provider = PROVIDERS[args.provider]()
    zoom = args.zoom
    print(f"Provider: {provider.name}  zoom: {zoom}\n")

    # Load zone geometry for negative sampling
    with open(ZONES_PATH) as f:
        zone_geom = shape(json.load(f)["geometry"])

    # ── Positives ─────────────────────────────────────────────────────────
    print("Loading positive spots …")
    raw_positives = load_positive_spots()
    print(f"  Total positives: {len(raw_positives)}")

    if args.max_pos and len(raw_positives) > args.max_pos:
        rng = random.Random(args.seed)
        raw_positives = rng.sample(raw_positives, args.max_pos)
        print(f"  Capped to {len(raw_positives)}")

    # Deduplicate at tile level
    pos_tile_map: dict[tuple[int, int], tuple] = {}
    for lat, lon, src in raw_positives:
        tx, ty = deg2tile(lat, lon, zoom)
        if (tx, ty) not in pos_tile_map:
            pos_tile_map[(tx, ty)] = (lat, lon, src)

    print(f"  Unique tiles: {len(pos_tile_map)}")

    # ── Negatives ─────────────────────────────────────────────────────────
    print("\nSampling negative points …")
    pos_coords = [(lat, lon) for lat, lon, _ in raw_positives]
    neg_points = sample_negatives(zone_geom, pos_coords, args.neg_count, args.seed)

    neg_tile_map: dict[tuple[int, int], tuple] = {}
    for lat, lon in neg_points:
        tx, ty = deg2tile(lat, lon, zoom)
        if (tx, ty) not in neg_tile_map:
            neg_tile_map[(tx, ty)] = (lat, lon, "negative")

    # ── Fetch tiles ────────────────────────────────────────────────────────
    manifest = []

    def fetch_and_save(tile_map, label, out_dir):
        saved = 0
        for i, ((tx, ty), (lat, lon, src)) in enumerate(tile_map.items()):
            img = fetch_tile(provider, tx, ty, zoom)
            if img is None:
                continue
            fname = f"{label}_{tx}_{ty}_{zoom}.png"
            img.save(os.path.join(out_dir, fname))
            manifest.append({
                "file":     f"tiles/{label}/{fname}",
                "label":    1 if label == "pos" else 0,
                "lat":      lat,
                "lon":      lon,
                "source":   src,
                "tile_x":   tx,
                "tile_y":   ty,
                "zoom":     zoom,
                "provider": provider.name,
            })
            saved += 1
            if (i + 1) % 50 == 0:
                print(f"  [{label}] {i+1}/{len(tile_map)} fetched …")
        return saved

    print(f"\nFetching {len(pos_tile_map)} positive tiles …")
    n_pos = fetch_and_save(pos_tile_map, "pos", f"{TRAINING_DIR}/tiles/pos")

    print(f"\nFetching {len(neg_tile_map)} negative tiles …")
    n_neg = fetch_and_save(neg_tile_map, "neg", f"{TRAINING_DIR}/tiles/neg")

    # ── Save manifest ──────────────────────────────────────────────────────
    meta = {
        "provider": provider.name,
        "zoom":     zoom,
        "n_pos":    n_pos,
        "n_neg":    n_neg,
        "total":    n_pos + n_neg,
        "samples":  manifest,
    }
    with open(MANIFEST_PATH, "w") as f:
        json.dump(meta, f, indent=2)

    print(f"\nDone: {n_pos} positives + {n_neg} negatives")
    print(f"Manifest → {MANIFEST_PATH}")


if __name__ == "__main__":
    main()
