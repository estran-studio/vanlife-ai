"""
Tier 2 Road-Clearings: Find camping spots at forest road endpoints.

Replaces the random polygon sampling of vision_lite.py with targeted
extraction from the AQ_ROUTES road network. The spots where forest roads
terminate or have explicit turnarounds are precisely where clearings exist.

Sources (priority order):
  1. "Demi-tour autorisé"  — explicitly marked turnarounds in the DB
  2. "Parc routier"        — rest areas on the road network
  3. Endpoints of "Accès aux ressources" dead-end forest roads

Workflow:
  - Filter all candidates to road_zones_free (public accessible land)
  - Deduplicate endpoints within ~200m grid
  - Fetch ESRI World Imagery tiles at zoom 17 (better than Sentinel-2 for
    small clearings: ~1m/px vs 10m/px)
  - Score with RGB heuristic for bare-ground clearing detection

Usage:
  python road_clearings.py [--provider esri] [--count 300] [--zoom 17] [--top 0.3]

Output:
  apps/web/static/data/vision_candidates.geojson
  apps/web/static/data/vision_all.json
"""

import argparse
import hashlib
import json
import math
import os
import random
import sys

import geopandas as gpd
import numpy as np
from PIL import Image
from shapely.geometry import Point, shape
from shapely.prepared import prep

sys.path.insert(0, os.path.dirname(__file__))
from providers import PROVIDERS

ROADS_PATH     = "packages/data-pipeline/raw/roads/AQ_ROUTES.shp"
ZONES_PATH     = "apps/web/static/data/road_zones_free.geojson"
OUTPUT_PATH    = "apps/web/static/data/vision_candidates.geojson"
ALL_PATH       = "apps/web/static/data/vision_all.json"
TILE_CACHE_DIR = "/tmp/vanlife_tile_cache"

os.makedirs(TILE_CACHE_DIR, exist_ok=True)


# ---------------------------------------------------------------------------
# Tile math
# ---------------------------------------------------------------------------

def deg2tile(lat: float, lon: float, zoom: int) -> tuple[int, int]:
    lat_r = math.radians(lat)
    n = 2 ** zoom
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n)
    return x, y


def tile_center(x: int, y: int, zoom: int) -> tuple[float, float]:
    n = 2 ** zoom
    def _lat(yi):
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * yi / n))))
    lon = (x + 0.5) / n * 360.0 - 180.0
    lat = _lat(y + 0.5)
    return lat, lon


# ---------------------------------------------------------------------------
# Tile caching
# ---------------------------------------------------------------------------

def _cache_path(provider_name: str, x: int, y: int, z: int) -> str:
    key = f"{provider_name}_{z}_{x}_{y}"
    h = hashlib.md5(key.encode()).hexdigest()
    return os.path.join(TILE_CACHE_DIR, f"{h}.png")


def get_tile_cached(provider, x: int, y: int, z: int) -> Image.Image:
    path = _cache_path(provider.name, x, y, z)
    if os.path.exists(path):
        return Image.open(path).convert("RGB")
    img = provider.get_tile(x, y, z)
    img.save(path)
    return img


# ---------------------------------------------------------------------------
# RGB clearing score (ESRI-optimised)
# ---------------------------------------------------------------------------

def clearing_score(img: Image.Image) -> float:
    """
    Score 0–1 for gravel/dirt clearing likelihood in RGB satellite imagery.

    Targets: warm tan/brown pixels (gravel pit, sandy soil, forest road end).
    Penalties: water, dense forest, bogs (olive + green-dominant), villages
               (bimodal block brightness = dark shadows + bright rooftops).
    """
    arr = np.array(img, dtype=np.float32)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]

    total = r + g + b + 1e-6
    green_dominance = (g / total).mean()
    brightness = total.mean() / (3.0 * 255.0)

    gray = 0.299 * r + 0.587 * g + 0.114 * b
    texture = gray.std() / 128.0

    rgb_max = np.maximum(np.maximum(r, g), b) + 1e-6
    rgb_min = np.minimum(np.minimum(r, g), b)
    per_pixel_sat = (rgb_max - rgb_min) / rgb_max
    hsv_sat = per_pixel_sat.mean()

    water_penalty = max(0.0, 0.15 - brightness) * 4.0

    bog_penalty = 0.0
    if hsv_sat > 0.14 and green_dominance > 0.35:
        bog_penalty = min((hsv_sat - 0.14) * 1.2, 0.15)

    bsz = 16
    h, w = gray.shape
    hb, wb = (h // bsz) * bsz, (w // bsz) * bsz
    blocks = gray[:hb, :wb].reshape(h // bsz, bsz, w // bsz, bsz)
    block_means = blocks.mean(axis=(1, 3))
    bimodal = float(block_means.std()) / 128.0
    urban_penalty = min(max(bimodal - 0.15, 0.0) * 1.5, 0.20)

    warm_mask = (r > g) & (g > b) & (per_pixel_sat > 0.05) & (per_pixel_sat < 0.40)
    warm_bonus = min(float(warm_mask.mean()) * 0.5, 0.20)

    score = (
        0.40 * (1.0 - green_dominance / 0.45)
        + 0.25 * brightness
        + 0.15 * (1.0 - min(texture, 1.0))
        + warm_bonus
        - water_penalty
        - bog_penalty
        - urban_penalty
    )
    return float(np.clip(score, 0.0, 1.0))


# ---------------------------------------------------------------------------
# Candidate extraction from road network
# ---------------------------------------------------------------------------

def extract_candidates(
    roads_path: str,
    zone_geom,
    count: int,
    seed: int,
) -> list[tuple[float, float, str]]:
    """
    Returns up to `count` (lat, lon, source) tuples inside zone_geom.

    Priority:
      1. Demi-tour autorisé & Parc routier centroids (always included first)
      2. Random sample of resource-road endpoints (deduplicated at ~200m grid)
    """
    print(f"Loading {roads_path} …")
    roads = gpd.read_file(roads_path)
    roads_wgs = roads.to_crs("EPSG:4326")
    zone_prep = prep(zone_geom)

    def _in_zone(lon, lat):
        return zone_prep.contains(Point(lon, lat))

    # ── Priority 1: explicit turnarounds and rest areas ────────────────────
    priority: list[tuple[float, float, str]] = []

    for caract, label in [("Demi-tour autorisé", "demi_tour"), ("Parc routier", "parc_routier")]:
        sub = roads_wgs[roads_wgs["CaractRte"] == caract]
        for geom in sub.geometry:
            c = geom.centroid
            if _in_zone(c.x, c.y):
                priority.append((c.y, c.x, label))
        print(f"  {caract} in zone: {sum(1 for _, _, s in priority if s == label)}")

    # ── Priority 2: endpoints of forest resource-access roads ──────────────
    mask = roads_wgs["ClsRte"].str.contains("Accès aux ressources", na=False)
    raw_endpoints: list[tuple[float, float, str]] = []
    for geom in roads_wgs[mask].geometry:
        coords = list(geom.coords)
        for lon, lat in (coords[0], coords[-1]):
            if _in_zone(lon, lat):
                raw_endpoints.append((lat, lon, "ressources_endpoint"))

    # Deduplicate at ~200m grid (0.002° ≈ 180m lat)
    seen: set[tuple[int, int]] = set()
    deduped: list[tuple[float, float, str]] = []
    for lat, lon, src in raw_endpoints:
        key = (round(lat / 0.002), round(lon / 0.002))
        if key not in seen:
            seen.add(key)
            deduped.append((lat, lon, src))

    print(f"  Resource road endpoints in zone: {len(raw_endpoints)} → {len(deduped)} after dedup")

    # ── Assemble: priority always first, then random sample of endpoints ───
    rng = random.Random(seed)
    if len(priority) >= count:
        return priority[:count]

    sample_n = count - len(priority)
    sampled = rng.sample(deduped, min(sample_n, len(deduped)))
    all_candidates = priority + sampled
    print(f"  Total candidates: {len(all_candidates)}")
    return all_candidates


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Road-endpoint camping clearing detector")
    parser.add_argument("--provider", default="esri", choices=list(PROVIDERS.keys()),
                        help="Satellite imagery provider")
    parser.add_argument("--count", type=int, default=300,
                        help="Max candidates to evaluate (priority spots always included)")
    parser.add_argument("--zoom", type=int, default=None,
                        help="Tile zoom level (default: provider max_zoom)")
    parser.add_argument("--top", type=float, default=0.30,
                        help="Fraction of top-scoring tiles to keep as candidates")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    provider = PROVIDERS[args.provider]()
    zoom = args.zoom if args.zoom is not None else provider.max_zoom
    print(f"Provider : {provider.name}")
    print(f"  {provider.description}")
    print(f"  zoom: {zoom}")

    print(f"\nLoading zone from {ZONES_PATH} …")
    with open(ZONES_PATH) as f:
        data = json.load(f)
    zone_geom = shape(data["geometry"])

    print()
    candidates = extract_candidates(ROADS_PATH, zone_geom, args.count, args.seed)

    # Deduplicate at tile level (multiple points may land on same tile)
    tile_map: dict[tuple[int, int], tuple[float, float, str]] = {}
    for lat, lon, src in candidates:
        tx, ty = deg2tile(lat, lon, zoom)
        if (tx, ty) not in tile_map:
            tile_map[(tx, ty)] = (lat, lon, src)

    unique_tiles = list(tile_map.keys())
    print(f"\n{len(unique_tiles)} unique tiles at zoom {zoom}")
    print("Fetching and scoring …\n")

    results = []
    for i, (tx, ty) in enumerate(unique_tiles):
        lat, lon, src = tile_map[(tx, ty)]
        try:
            cached_before = os.path.exists(_cache_path(provider.name, tx, ty, zoom))
            img = get_tile_cached(provider, tx, ty, zoom)
            score = provider.score(img) if hasattr(provider, "score") else clearing_score(img)
            clat, clon = tile_center(tx, ty, zoom)
            results.append({
                "lat":      clat,
                "lon":      clon,
                "score":    round(score, 4),
                "tile_x":   tx,
                "tile_y":   ty,
                "zoom":     zoom,
                "provider": provider.name,
                "source":   src,
                "tile_url": provider.tile_url(tx, ty, zoom),
            })
            label = "cache" if cached_before else "net  "
            src_short = {"demi_tour": "DEMI", "parc_routier": "PARC", "ressources_endpoint": "ROAD"}[src]
            print(f"  [{i+1:3d}/{len(unique_tiles)}] ({clat:.4f}, {clon:.4f})  "
                  f"score={score:.3f}  [{src_short}] [{label}]")
        except Exception as e:
            print(f"  [{i+1:3d}/{len(unique_tiles)}] ERROR: {e}")

    if not results:
        print("No results — exiting.")
        return

    results.sort(key=lambda r: r["score"], reverse=True)

    all_out = {
        "provider":    provider.name,
        "attribution": provider.attribution,
        "zoom":        zoom,
        "results":     results,
    }
    with open(ALL_PATH, "w") as f:
        json.dump(all_out, f, separators=(",", ":"))
    print(f"\nAll results → {ALL_PATH}  ({len(results)} tiles, {os.path.getsize(ALL_PATH)//1024} KB)")

    keep = max(1, int(len(results) * args.top))
    top_results = results[:keep]
    print(f"Keeping top {keep}/{len(results)}  (score ≥ {top_results[-1]['score']:.3f})")

    features = [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]},
            "properties": {
                "score":    r["score"],
                "provider": r["provider"],
                "source":   r["source"],
                "zoom":     r["zoom"],
            },
        }
        for r in top_results
    ]

    out = {
        "type": "FeatureCollection",
        "properties": {
            "provider":      provider.name,
            "attribution":   provider.attribution,
            "zoom":          zoom,
            "total_sampled": len(results),
            "top_fraction":  args.top,
        },
        "features": features,
    }
    with open(OUTPUT_PATH, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    print(f"Written → {OUTPUT_PATH}  ({len(features)} candidates, {os.path.getsize(OUTPUT_PATH)//1024} KB)")


if __name__ == "__main__":
    main()
