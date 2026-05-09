"""Step: build road corridors and split free vs paid by overlapping with
PATP-named (paid) zones.

Mirrors packages/data-pipeline/scripts/generate_road_zones.py.
"""
from __future__ import annotations

import json
import os
import time

import pandas as pd
import pyproj
from shapely import from_wkb
from shapely.geometry import mapping, shape
from shapely.ops import transform, unary_union

from ..region import Region


def _round_coords(obj, decimals: int):
    if isinstance(obj, list):
        return [_round_coords(v, decimals) for v in obj]
    if isinstance(obj, float):
        return round(obj, decimals)
    return obj


def _write_geojson_feature(geom, label, path, coord_decimals: int):
    geom_dict = dict(mapping(geom))
    geom_dict["coordinates"] = _round_coords(geom_dict.get("coordinates"), coord_decimals)
    out = json.dumps(
        {"type": "Feature", "properties": {"label": label}, "geometry": geom_dict},
        separators=(",", ":"),
    )
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(out)
    print(f"    wrote {path} ({len(out) // 1024} KB)")


def _select_roads_parquet(region: Region) -> tuple[str, str]:
    """Return (parquet_path, source_kind) where source_kind is 'osm' or
    'shapefile'. OSM-derived data wins when present — it's pre-filtered to
    drivable highways at download time, so no class filter is needed here.
    """
    osm_path = region.output_dir / "quebec_roads_osm.parquet"
    if osm_path.exists():
        return str(osm_path), "osm"
    shp_path = region.output_dir / "quebec_roads.parquet"
    if shp_path.exists():
        return str(shp_path), "shapefile"
    raise FileNotFoundError(
        f"No roads parquet found — expected one of {osm_path}, {shp_path}. "
        "Run the download step first."
    )


def run(region: Region) -> None:
    public_src = region.sources["public_lands"]
    refined_parquet = region.output_dir / "quebec_tde_refined.parquet"
    if not refined_parquet.exists():
        raise FileNotFoundError(f"{refined_parquet} missing — run refine_lands first")

    roads_parquet, roads_kind = _select_roads_parquet(region)
    print(f"  roads source: {os.path.basename(roads_parquet)} ({roads_kind})")

    paid_name_values = region.taxonomy.public_lands_paid_values()
    public_name_col = public_src.columns.get("name", "NOM_ZONE")

    cfg = region.step_config("road_zones")
    buffer_m = cfg["buffer_m"]
    simplify_m = cfg["simplify_tolerance_m"]
    coord_decimals = cfg["coord_decimals"]

    to_metric = pyproj.Transformer.from_crs("EPSG:4326", region.roads_crs, always_xy=True).transform
    to_wgs = pyproj.Transformer.from_crs(region.roads_crs, "EPSG:4326", always_xy=True).transform

    df = pd.read_parquet(roads_parquet)
    if roads_kind == "osm":
        # OSM downloader already kept only the configured highway types.
        resource = df
        print(f"    {len(df)} OSM ways (pre-filtered at download)")
    else:
        # AQréseau fallback: filter by the regional resource-road class prefix.
        roads_src = region.sources.get("roads") or next(
            (s for s in region.sources.values() if s.type == "shapefile"), None
        )
        roads_class_col = (roads_src.columns.get("class") if roads_src else None) or "ClsRte"
        resource_prefix = (
            region.taxonomy.roads_resource_prefix
            or (roads_src.extras.get("resource_road_filter") if roads_src else None)
            or "Accès aux ressources"
        )
        resource = df[df[roads_class_col].str.startswith(resource_prefix, na=False)]
        print(f"    {len(df)} total roads → {len(resource)} resource-access roads")

    lines, errors = [], 0
    for wkb in resource["geom"]:
        try:
            lines.append(from_wkb(wkb))
        except Exception:
            errors += 1
    print(f"    {len(lines)} centrelines loaded ({errors} errors)")

    print(f"  Unioning + buffering ({buffer_m} m) ...")
    network = unary_union(lines)
    t0 = time.time()
    corridor = network.buffer(buffer_m)
    print(f"    buffered in {time.time() - t0:.1f}s")

    print("  Loading paid PATP zones for split ...")
    paid_df = pd.read_parquet(refined_parquet)
    paid_df = paid_df[paid_df[public_name_col].isin(paid_name_values)]
    print(f"    {len(paid_df)} paid features")
    paid_geoms = []
    for _, row in paid_df.iterrows():
        try:
            wgs = shape(json.loads(row["geometry_json"]))
            paid_geoms.append(transform(to_metric, wgs))
        except Exception:
            pass
    paid_union = unary_union(paid_geoms) if paid_geoms else None

    if paid_union is not None:
        paid_corridor = corridor.intersection(paid_union)
        free_corridor = corridor.difference(paid_union)
    else:
        paid_corridor = None
        free_corridor = corridor

    print("  Writing GeoJSON outputs ...")
    free_path = str(region.web_data_dir / "road_zones_free.geojson")
    paid_path = str(region.web_data_dir / "road_zones_paid.geojson")
    free_simple = transform(to_wgs, free_corridor.simplify(simplify_m, preserve_topology=True))
    _write_geojson_feature(free_simple, "free", free_path, coord_decimals)
    if paid_corridor is not None:
        paid_simple = transform(to_wgs, paid_corridor.simplify(simplify_m, preserve_topology=True))
        _write_geojson_feature(paid_simple, "paid", paid_path, coord_decimals)
