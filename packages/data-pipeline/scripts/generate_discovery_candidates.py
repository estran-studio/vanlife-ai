"""
Tier 1 discovery: one bivouac candidate per resource-access road segment.

Strategy:
  - Project each road to EPSG:32198 (metres).
  - Take the geometric midpoint.
  - Offset 150 m perpendicular to the road direction so the marker sits
    beside the road rather than on it.
  - Deduplicate: drop candidates within 500 m of an already-kept one
    (handles adjacent short segments that would otherwise cluster).

Output: packages/data-pipeline/output/discovery_candidates.parquet
Columns: lng, lat, nom_zone, vocation, road_name, road_id
"""

import json
import math
import os

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pyproj
from shapely.geometry import Point, shape
from shapely.ops import transform

OUTPUT_DIR = "packages/data-pipeline/output"
MIN_ROAD_LENGTH_M = 200      # skip stub segments shorter than this
PERP_OFFSET_M     = 150      # metres to shift off the road centreline
DEDUP_RADIUS_DEG  = 0.005    # ~500 m: drop candidates closer than this

to_qc  = pyproj.Transformer.from_crs("EPSG:4326", "EPSG:32198", always_xy=True).transform
to_wgs = pyproj.Transformer.from_crs("EPSG:32198", "EPSG:4326", always_xy=True).transform


def midpoint_with_offset(geom_wgs84, offset_m: float, side: int) -> Point | None:
    """
    Return the road midpoint shifted `offset_m` metres perpendicular to the
    road direction. `side` is +1 or -1 to alternate left/right.
    """
    geom_qc = transform(to_qc, geom_wgs84)
    length = geom_qc.length
    if length < MIN_ROAD_LENGTH_M:
        return None

    mid_d  = length / 2.0
    delta  = min(30.0, length * 0.05)          # tangent probe distance
    p_before = geom_qc.interpolate(max(0.0, mid_d - delta))
    p_after  = geom_qc.interpolate(min(length, mid_d + delta))

    dx = p_after.x - p_before.x
    dy = p_after.y - p_before.y
    norm = math.hypot(dx, dy)
    if norm < 1e-6:
        return None

    # perpendicular unit vector (rotate 90° CCW, then apply side)
    px = -dy / norm * offset_m * side
    py =  dx / norm * offset_m * side

    mid = geom_qc.interpolate(mid_d)
    return Point(mid.x + px, mid.y + py)


def dedup(candidates: list[dict], radius: float) -> list[dict]:
    """Greedy spatial dedup in degree space."""
    kept: list[dict] = []
    arr = np.empty((0, 2), dtype=float)
    for c in candidates:
        pt = np.array([[c["lng"], c["lat"]]])
        if arr.shape[0] > 0 and np.sqrt(((arr - pt) ** 2).sum(axis=1)).min() < radius:
            continue
        kept.append(c)
        arr = np.vstack([arr, pt]) if arr.shape[0] else pt
    return kept


def main():
    roads_path = os.path.join(OUTPUT_DIR, "discovery_zones.parquet")
    out_path   = os.path.join(OUTPUT_DIR, "discovery_candidates.parquet")
    web_path   = "apps/web/static/data/discovery_candidates.parquet"

    print("Loading roads …")
    df = pd.read_parquet(roads_path)
    print(f"  {len(df)} road features")

    candidates = []
    skipped = 0

    for i, (_, row) in enumerate(df.iterrows()):
        try:
            geom = shape(json.loads(row["geometry_json"]))
        except Exception:
            skipped += 1
            continue

        side = 1 if i % 2 == 0 else -1   # alternate sides to avoid bias
        pt_qc = midpoint_with_offset(geom, PERP_OFFSET_M, side)
        if pt_qc is None:
            skipped += 1
            continue

        pt_wgs = transform(to_wgs, pt_qc)
        candidates.append({
            "lng":       round(pt_wgs.x, 6),
            "lat":       round(pt_wgs.y, 6),
            "nom_zone":  row.get("NOM_ZONE", ""),
            "vocation":  row.get("VOCATION", ""),
            "road_name": row.get("NomRte", "") or "",
            "road_id":   row.get("IdRte", ""),
        })

    print(f"  {len(candidates)} raw candidates ({skipped} roads skipped)")

    print("Deduplicating …")
    candidates = dedup(candidates, DEDUP_RADIUS_DEG)
    print(f"  {len(candidates)} candidates after dedup")

    table = pa.Table.from_pylist(candidates)
    pq.write_table(table, out_path)
    print(f"Written → {out_path}")
    pq.write_table(table, web_path)
    print(f"Copied  → {web_path}")


if __name__ == "__main__":
    main()
