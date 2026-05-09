"""
Tier 1 discovery: accessible road corridors split by access type.

Uses MTQ resource-access road centrelines (4837 linestrings):
  union → buffer 1km → split into FREE vs PAID using PATP TDE zone polygons.

Outputs:
  apps/web/static/data/road_zones_free.geojson  — corridors outside paid zones
  apps/web/static/data/road_zones_paid.geojson  — corridors inside ZEC/Réserve/Pourvoirie
"""

import json
import os
import time

import pandas as pd
import pyproj
from shapely import from_wkb
from shapely.geometry import mapping, shape
from shapely.ops import transform, unary_union

BUFFER_M   = 1000  # metres each side of road centreline
SIMPLIFY_M = 50    # metres tolerance for final simplification

OUTPUT_DIR = "packages/data-pipeline/output"
FREE_PATH  = "apps/web/static/data/road_zones_free.geojson"
PAID_PATH  = "apps/web/static/data/road_zones_paid.geojson"

# MTQ roads: EPSG:3798 (NAD83/CSRS MTM zone 8, metres)
to_wgs  = pyproj.Transformer.from_crs("EPSG:3798", "EPSG:4326", always_xy=True).transform
to_3798 = pyproj.Transformer.from_crs("EPSG:4326", "EPSG:3798", always_xy=True).transform

PAID_ZONE_NAMES = [
    "Zone d'exploitation contrôlée",
    "Zec",
    "Réserve faunique",
    "Pourvoirie avec droits exclusifs",
]


def build_road_corridor(output_dir: str):
    print("Loading MTQ resource-access road centrelines …")
    df = pd.read_parquet(os.path.join(output_dir, "quebec_roads.parquet"))
    resource = df[df["ClsRte"].str.startswith("Accès aux ressources", na=False)]
    print(f"  {len(df)} total roads → {len(resource)} resource-access roads")

    lines, errors = [], 0
    for wkb in resource["geom"]:
        try:
            lines.append(from_wkb(wkb))
        except Exception:
            errors += 1
    print(f"  {len(lines)} centrelines loaded ({errors} errors)")

    print("  Unioning road network …")
    network = unary_union(lines)

    print(f"  Buffering {BUFFER_M} m …")
    t0 = time.time()
    corridor = network.buffer(BUFFER_M)
    print(f"  Done in {time.time()-t0:.1f}s")
    return corridor  # in EPSG:3798


def build_paid_zones(output_dir: str):
    print("Loading PATP paid zones (ZEC / Réserve / Pourvoirie) …")
    df = pd.read_parquet(os.path.join(output_dir, "quebec_tde_refined.parquet"))
    paid_df = df[df["NOM_ZONE"].isin(PAID_ZONE_NAMES)]
    print(f"  {len(paid_df)} paid zone features")

    geoms = []
    for _, row in paid_df.iterrows():
        try:
            geom_wgs = shape(json.loads(row["geometry_json"]))
            geoms.append(transform(to_3798, geom_wgs))  # reproject to EPSG:3798
        except Exception:
            pass

    print(f"  {len(geoms)} valid geometries")
    paid_union = unary_union(geoms)
    return paid_union  # in EPSG:3798


def write_geojson(geom_3798, label: str, path: str):
    geom_simple = geom_3798.simplify(SIMPLIFY_M, preserve_topology=True)
    geom_wgs    = transform(to_wgs, geom_simple)

    def round_coords(obj, decimals=4):
        if isinstance(obj, (list, tuple)):
            return [round_coords(v, decimals) for v in obj]
        if isinstance(obj, float):
            return round(obj, decimals)
        return obj

    geom_rounded = dict(mapping(geom_wgs))
    geom_rounded["coordinates"] = round_coords(geom_rounded["coordinates"])

    out = json.dumps({
        "type":       "Feature",
        "properties": {"label": label},
        "geometry":   geom_rounded,
    }, separators=(",", ":"))

    with open(path, "w") as f:
        f.write(out)
    print(f"  Written → {path}  ({len(out)//1024} KB)")


def main():
    corridor   = build_road_corridor(OUTPUT_DIR)
    paid_zones = build_paid_zones(OUTPUT_DIR)

    print("Splitting corridors into free vs paid …")
    t0 = time.time()
    paid_corridor = corridor.intersection(paid_zones)
    free_corridor = corridor.difference(paid_zones)
    print(f"  Done in {time.time()-t0:.1f}s")

    print("Writing GeoJSON files …")
    write_geojson(free_corridor, "Zone accessible (accès libre)", FREE_PATH)
    write_geojson(paid_corridor, "Zone accessible (ZEC / Réserve / Pourvoirie)", PAID_PATH)


if __name__ == "__main__":
    main()
