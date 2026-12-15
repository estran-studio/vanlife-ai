"""Step: build road corridors and split free vs paid by overlapping with
PATP-named (paid) zones.

Pipeline note: this step originally targeted ~5k AQréseau "Accès aux
ressources" lines. With OSM-via-Overpass we now process ~280k OSM ways,
which makes a naive `unary_union(lines).buffer(...)` blow up to 45+ GB
of RAM. The current implementation:

  1. Loads the public-lands mask (free + paid) from the refined parquet.
  2. Spatial-prefilters road centerlines via STRtree to those that touch
     the mask — typically drops 80-90 % of input.
  3. Buffers each surviving line individually (vectorised), then merges
     buffered polygons in chunks via cascaded `unary_union`. Polygons of
     short lines unify cheaply; this stays bounded in memory.
  4. Splits free vs paid by intersecting the corridor against the paid
     subset of the mask.
"""
from __future__ import annotations

import json
import os
import time

import geopandas as gpd
import pandas as pd
import pyproj
from shapely import from_wkb
from shapely.geometry import mapping, shape
from shapely.ops import transform, unary_union
from shapely.strtree import STRtree

from ..region import Region

# Buffering ~280k LineStrings in one shot is fine memory-wise (each line is
# small) but the subsequent unary_union of 280k polygons is not. Process the
# buffered polygons in chunks and recursively reduce.
_UNION_CHUNK = 5000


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

    tax = region.taxonomy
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

    # ── Public-lands mask (in metric CRS) ───────────────────────────────
    print("  Loading public-lands mask + paid subset ...")
    tde_df = pd.read_parquet(refined_parquet)
    paid_subset = tde_df[
        tde_df[public_name_col].map(lambda v: tax.paid_public_lands_label(public_name_col, v)).notna()
    ]
    print(f"    {len(tde_df)} public-land features ({len(paid_subset)} paid)")

    public_geoms_metric: list = []
    paid_geoms_metric: list = []
    paid_idx_set = set(paid_subset.index)
    for idx, gj in tde_df["geometry_json"].items():
        try:
            g_metric = transform(to_metric, shape(json.loads(gj)))
        except Exception:
            continue
        public_geoms_metric.append(g_metric)
        if idx in paid_idx_set:
            paid_geoms_metric.append(g_metric)

    t0 = time.time()
    public_mask = unary_union(public_geoms_metric) if public_geoms_metric else None
    paid_union = unary_union(paid_geoms_metric) if paid_geoms_metric else None
    print(
        f"    public mask area={public_mask.area / 1e6:.0f} km², "
        f"paid={paid_union.area / 1e6 if paid_union else 0:.0f} km² "
        f"(unioned in {time.time() - t0:.1f}s)"
    )

    # ── Spatial pre-filter: only ways touching public lands ─────────────
    if public_mask is not None and lines:
        print(f"  Pre-filtering {len(lines)} ways against public-lands mask ...")
        t0 = time.time()
        tree = STRtree(lines)
        keep = sorted(int(i) for i in tree.query(public_mask, predicate="intersects"))
        relevant = [lines[i] for i in keep]
        print(
            f"    {len(relevant)}/{len(lines)} kept "
            f"({100 * len(relevant) / max(len(lines), 1):.1f}%, "
            f"{time.time() - t0:.1f}s)"
        )
    else:
        relevant = lines

    # ── Buffer each line, union in chunks (cascaded) ────────────────────
    print(f"  Buffering ({buffer_m} m) + cascaded union by chunks of {_UNION_CHUNK} ...")
    t0 = time.time()
    gs = gpd.GeoSeries(relevant, crs=region.roads_crs)
    buffered = gs.buffer(buffer_m)
    print(f"    buffered {len(buffered)} polygons in {time.time() - t0:.1f}s")

    chunks = []
    t0 = time.time()
    for k in range(0, len(buffered), _UNION_CHUNK):
        chunk_union = unary_union(list(buffered.iloc[k : k + _UNION_CHUNK]))
        chunks.append(chunk_union)
        if (k // _UNION_CHUNK) % 5 == 0:
            print(f"    chunk {k // _UNION_CHUNK + 1}/{(len(buffered) + _UNION_CHUNK - 1) // _UNION_CHUNK}")
    corridor = unary_union(chunks) if chunks else None
    print(f"    final corridor unioned in {time.time() - t0:.1f}s")

    # ── Split free vs paid using the paid subset of the mask ────────────
    if corridor is None:
        print("  No corridor produced — skipping write")
        return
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
