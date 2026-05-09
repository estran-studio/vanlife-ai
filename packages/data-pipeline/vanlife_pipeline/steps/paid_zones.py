"""Step: union all paid/restricted polygons into apps/web/static/data/<id>/paid_zones.geojson.

Sources:
  - PATP TDE refined parquet (taxonomy.public_lands_paid)
  - Protected-areas shapefile (taxonomy.protected_areas_paid)

Output is reprojected to WGS84, simplified at 100 m tolerance, coords
rounded to 4 decimals — keeps payload small enough for browser fetch.
"""
from __future__ import annotations

import json
import os

import geopandas as gpd
import pandas as pd
import pyproj
from shapely.geometry import mapping, shape
from shapely.ops import transform
from shapely.validation import make_valid

from ..region import Region


def _round_coords(obj, decimals: int):
    if isinstance(obj, list):
        return [_round_coords(v, decimals) for v in obj]
    if isinstance(obj, float):
        return round(obj, decimals)
    return obj


def _emit_feature(geom, props, coord_decimals: int):
    if geom is None or geom.is_empty:
        return None
    g = mapping(geom)
    g["coordinates"] = _round_coords(g.get("coordinates"), coord_decimals)
    return {"type": "Feature", "geometry": g, "properties": props}


def run(region: Region) -> None:
    refined_parquet = region.output_dir / "quebec_tde_refined.parquet"
    if not refined_parquet.exists():
        raise FileNotFoundError(f"{refined_parquet} missing — run refine_lands first")

    public_src = region.sources["public_lands"]
    pa_src = region.sources.get("protected_areas")

    name_col = public_src.columns.get("name", "NOM_ZONE")

    cfg = region.step_config("paid_zones")
    simplify_m = cfg["simplify_tolerance_m"]
    coord_decimals = cfg["coord_decimals"]

    # Reproject everything to a metric CRS for simplify, then back to WGS84.
    metric_crs = region.roads_crs  # any local metric CRS works
    to_metric = pyproj.Transformer.from_crs("EPSG:4326", metric_crs, always_xy=True).transform
    to_wgs = pyproj.Transformer.from_crs(metric_crs, "EPSG:4326", always_xy=True).transform

    def simplify(geom):
        if geom is None or geom.is_empty:
            return None
        m = transform(to_metric, geom).simplify(simplify_m, preserve_topology=True)
        if m.is_empty:
            return None
        return transform(to_wgs, m)

    feats = []

    # PATP paid (already in WGS84 via geometry_json).
    print(f"  PATP paid zones from {refined_parquet}")
    df = pd.read_parquet(refined_parquet)
    paid_value_to_label = {}
    for entry in region.taxonomy.public_lands_paid:
        if entry.source_field != name_col:
            continue
        for v in entry.values:
            paid_value_to_label[v] = entry.label_key
    df = df[df[name_col].isin(paid_value_to_label.keys())]
    print(f"    {len(df)} features")
    for _, row in df.iterrows():
        gj = row.get("geometry_json")
        if not gj:
            continue
        try:
            geom = make_valid(shape(json.loads(gj)))
        except Exception:
            continue
        f = _emit_feature(
            simplify(geom),
            {
                "name": row[name_col],
                "source": "public_lands",
                "designation": paid_value_to_label.get(row[name_col], row[name_col]),
            },
            coord_decimals,
        )
        if f:
            feats.append(f)

    # Protected areas (shapefile).
    if pa_src:
        shp = str(region.raw_dir / pa_src.archive / pa_src.shapefile)
        print(f"  Protected areas from {shp}")
        if not os.path.exists(shp):
            print("    skip — shapefile missing (run download first)")
        else:
            gdf = gpd.read_file(shp, engine="pyogrio")
            desig_col = pa_src.columns.get("designation", "DESIG_GR")
            name_col_pa = pa_src.columns.get("name", "TOPONYME")

            allowed = {}
            for entry in region.taxonomy.protected_areas_paid:
                if entry.source_field != desig_col:
                    continue
                for v in entry.values:
                    allowed[v] = entry.label_key
            before = len(gdf)
            gdf = gdf[gdf[desig_col].isin(allowed.keys())]
            print(f"    {len(gdf)} / {before} match selected categories")
            gdf = gdf.to_crs("EPSG:4326")
            for _, row in gdf.iterrows():
                geom = row.geometry
                if geom is None or geom.is_empty:
                    continue
                try:
                    geom = make_valid(geom)
                except Exception:
                    pass
                f = _emit_feature(
                    simplify(geom),
                    {
                        "name": row.get(name_col_pa) or "",
                        "source": "protected_areas",
                        "designation": allowed.get(row[desig_col], row[desig_col]),
                    },
                    coord_decimals,
                )
                if f:
                    feats.append(f)

    out_path = str(region.web_data_dir / "paid_zones.geojson")
    print(f"  Total: {len(feats)} features")
    with open(out_path, "w") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f, separators=(",", ":"))
    size = os.path.getsize(out_path) / 1024 / 1024
    print(f"  Wrote {out_path} ({size:.1f} MB)")
