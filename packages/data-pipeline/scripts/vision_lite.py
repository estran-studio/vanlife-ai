"""
Tier 2 Vision-Lite: scan road corridor zones for camping clearings.

Workflow:
  1. Load road_zones_free.geojson (free accessible road corridors)
  2. Sample N random points inside the polygon
  3. For each point, fetch a satellite tile via the chosen provider
  4. Score the tile for clearing potential (low vegetation, open ground)
  5. Write top candidates to vision_candidates.geojson

Usage:
  python vision_lite.py [--provider esri] [--count 300] [--zoom 17] [--top 0.3]

Output:
  apps/web/static/data/vision_candidates.geojson
"""

import argparse
import hashlib
import json
import math
import os
import random
import sys

import numpy as np
from PIL import Image
from shapely.geometry import Point, shape

sys.path.insert(0, os.path.dirname(__file__))
from providers import PROVIDERS

ZONES_PATH     = "apps/web/static/data/road_zones_free.geojson"
OUTPUT_PATH    = "apps/web/static/data/vision_candidates.geojson"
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
    """Return (lat, lon) of the tile center."""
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
# Clearing score (RGB heuristic — no NIR)
# ---------------------------------------------------------------------------

def clearing_score(img: Image.Image) -> float:
    """
    Score 0–1, higher = more likely a clearing.

    Clearings vs dense forest in RGB satellite imagery:
    - Less green saturation (lower g/(r+g+b) ratio)
    - Medium-to-high brightness (not water dark, not shadow)
    - Lower spatial texture variance (uniform open ground)

    Water bodies are dark → penalized by the brightness component.
    Dense forest is dark green → penalized by green_dominance + brightness.
    Urban areas (gray) score high here — downstream VLM filters those out.
    """
    arr = np.array(img, dtype=np.float32)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]

    total = r + g + b + 1e-6
    green_dominance = (g / total).mean()  # forest ≈ 0.38, clearing ≈ 0.30

    brightness = total.mean() / (3.0 * 255.0)  # 0–1

    gray = 0.299 * r + 0.587 * g + 0.114 * b
    texture = gray.std() / 128.0  # normalize; 0 = uniform, 1 = chaotic

    # Penalize water (very dark): brightness < 0.15
    water_penalty = max(0.0, 0.15 - brightness) * 4.0

    score = (
        0.45 * (1.0 - green_dominance / 0.45)  # lower green → better
        + 0.30 * brightness                     # brighter → better
        + 0.25 * (1.0 - min(texture, 1.0))     # less texture → better
        - water_penalty
    )
    return float(np.clip(score, 0.0, 1.0))


# ---------------------------------------------------------------------------
# Point sampling inside a polygon
# ---------------------------------------------------------------------------

def sample_points_in_polygon(geom, n: int, seed: int = 42) -> list[tuple[float, float]]:
    """Random uniform sampling inside a (Multi)Polygon."""
    rng = random.Random(seed)
    minx, miny, maxx, maxy = geom.bounds
    points = []
    attempts = 0
    max_attempts = n * 50

    while len(points) < n and attempts < max_attempts:
        lon = rng.uniform(minx, maxx)
        lat = rng.uniform(miny, maxy)
        if geom.contains(Point(lon, lat)):
            points.append((lat, lon))
        attempts += 1

    if len(points) < n:
        print(f"  Warning: only found {len(points)}/{n} points after {attempts} attempts")

    return points


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Vision-Lite clearing detector")
    parser.add_argument("--provider", default="esri", choices=list(PROVIDERS.keys()),
                        help="Satellite imagery provider")
    parser.add_argument("--count", type=int, default=200,
                        help="Number of candidate points to sample")
    parser.add_argument("--zoom", type=int, default=16,
                        help="Tile zoom level (14–17)")
    parser.add_argument("--top", type=float, default=0.30,
                        help="Fraction of top-scoring tiles to keep (0–1)")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    provider = PROVIDERS[args.provider]()
    print(f"Provider : {provider.name}")
    print(f"  {provider.description}")

    # Load free road corridors
    print(f"\nLoading zones from {ZONES_PATH} …")
    with open(ZONES_PATH) as f:
        data = json.load(f)
    geom = shape(data["geometry"])
    print(f"  Geometry type: {geom.geom_type}")

    # Sample points
    print(f"\nSampling {args.count} points (seed={args.seed}) …")
    points = sample_points_in_polygon(geom, args.count, seed=args.seed)
    print(f"  {len(points)} points sampled")

    # Deduplicate tile coords (multiple points may hit the same tile)
    tile_map: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for lat, lon in points:
        tx, ty = deg2tile(lat, lon, args.zoom)
        tile_map.setdefault((tx, ty), []).append((lat, lon))

    unique_tiles = list(tile_map.keys())
    print(f"  {len(unique_tiles)} unique tiles at zoom {args.zoom}")

    # Fetch and score
    print(f"\nFetching and scoring tiles …")
    results = []
    for i, (tx, ty) in enumerate(unique_tiles):
        try:
            img = get_tile_cached(provider, tx, ty, args.zoom)
            score = clearing_score(img)
            clat, clon = tile_center(tx, ty, args.zoom)
            results.append({
                "lat": clat,
                "lon": clon,
                "score": round(score, 4),
                "tile_x": tx,
                "tile_y": ty,
                "zoom": args.zoom,
                "provider": provider.name,
            })
            cached = "cache" if os.path.exists(_cache_path(provider.name, tx, ty, args.zoom)) else "net"
            print(f"  [{i+1:3d}/{len(unique_tiles)}] ({clat:.4f}, {clon:.4f})  score={score:.3f}  [{cached}]")
        except Exception as e:
            print(f"  [{i+1:3d}/{len(unique_tiles)}] ERROR: {e}")

    if not results:
        print("No results — exiting.")
        return

    # Keep top fraction
    results.sort(key=lambda r: r["score"], reverse=True)
    keep = max(1, int(len(results) * args.top))
    top_results = results[:keep]
    print(f"\nKeeping top {keep}/{len(results)} candidates (score ≥ {top_results[-1]['score']:.3f})")

    # Write GeoJSON
    features = []
    for r in top_results:
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]},
            "properties": {
                "score":    r["score"],
                "provider": r["provider"],
                "zoom":     r["zoom"],
            },
        })

    out = {
        "type": "FeatureCollection",
        "properties": {
            "provider":    provider.name,
            "attribution": provider.attribution,
            "zoom":        args.zoom,
            "total_sampled": len(results),
            "top_fraction":  args.top,
        },
        "features": features,
    }

    with open(OUTPUT_PATH, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    print(f"\nWritten → {OUTPUT_PATH}  ({len(features)} candidates, {os.path.getsize(OUTPUT_PATH)//1024} KB)")


if __name__ == "__main__":
    main()
