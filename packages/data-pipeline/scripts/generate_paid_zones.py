"""
Generates apps/web/static/data/paid_zones.geojson — a unified polygon layer
of every zone where free wild camping is NOT permitted.

Sources combined:
  1. PATP TDE refined (`output/quebec_tde_refined.parquet`) — ZEC, Réserve faunique,
     Pourvoirie avec droits exclusifs (camping payant ou contrôlé).
  2. Registre des aires protégées (`raw/aires_protegees/.../AP_REG_S.shp`) — every
     national park (Qc + Canada), réserve écologique/aquatique/biodiversité,
     réserve nationale de faune, refuge faunique/oiseaux migrateurs, parc marin.

Hard refuges/habitats too small/numerous to be useful (Refuge biologique 3110,
Habitat faunique 1095, etc.) are excluded — they'd clutter the map and most
allow restricted access anyway.

Output: GeoJSON FeatureCollection in EPSG:4326, one feature per zone, with
properties { name, source, designation }.
"""
import json
import os

import geopandas as gpd
import pandas as pd
import pyproj
from shapely.geometry import mapping, shape
from shapely.ops import transform
from shapely.validation import make_valid

# Simplification tolerance in metres. The mask is meant for visual exclusion at
# zoom 7-11; ~100 m precision is invisible on screen but slashes payload size.
SIMPLIFY_M = 100
COORD_DECIMALS = 4

# Project to a metric CRS for simplify (3798 = NAD83/CSRS MTM zone 8, used elsewhere
# in this pipeline) then back to WGS84.
to_3798 = pyproj.Transformer.from_crs("EPSG:4326", "EPSG:3798", always_xy=True).transform
to_wgs  = pyproj.Transformer.from_crs("EPSG:3798", "EPSG:4326", always_xy=True).transform


def simplify_geom(geom):
    if geom is None or geom.is_empty:
        return None
    metric = transform(to_3798, geom)
    simple = metric.simplify(SIMPLIFY_M, preserve_topology=True)
    if simple.is_empty:
        return None
    return transform(to_wgs, simple)


def round_coords(obj, decimals=COORD_DECIMALS):
    if isinstance(obj, list):
        return [round_coords(v, decimals) for v in obj]
    if isinstance(obj, float):
        return round(obj, decimals)
    return obj


def emit_feature(geom, name, source, designation):
    if geom is None or geom.is_empty:
        return None
    geom_dict = mapping(geom)
    geom_dict["coordinates"] = round_coords(geom_dict.get("coordinates"))
    return {
        "type": "Feature",
        "geometry": geom_dict,
        "properties": {"name": name, "source": source, "designation": designation},
    }

OUTPUT_PATH    = "apps/web/static/data/paid_zones.geojson"
TDE_PARQUET    = "packages/data-pipeline/output/quebec_tde_refined.parquet"
AP_REG_SHP     = "packages/data-pipeline/raw/aires_protegees/registre_aires_prot/AP_REG_S.shp"

# PATP NOM_ZONE values that are "paid" — camping requires fee or permit.
PATP_PAID = {
    "Zone d'exploitation contrôlée": "ZEC",
    "Zec": "ZEC",
    "Réserve faunique": "Réserve faunique (SÉPAQ)",
    "Pourvoirie avec droits exclusifs": "Pourvoirie",
}

# Aires-protégées categories (DESIG_GR) where wild camping is prohibited or
# controlled. Excludes private/voluntary categories and very small refuges.
AP_PAID = {
    "Parc national du Québec",
    "Parc national et réserve de parc national du Canada",
    "Parc marin du Saguenay - Saint-Laurent",
    "Parc de la Commission de la capitale nationale (Canada)",
    "Réserve écologique",
    "Réserve aquatique",
    "Réserve de biodiversité",
    "Réserve de territoire aux fins d'aire protégée",
    "Réserve marine",
    "Réserve nationale de faune",
    "Refuge d'oiseaux migrateurs",
    "Refuge faunique",
}


def load_patp_paid():
    print(f"Loading PATP paid zones from {TDE_PARQUET} ...")
    df = pd.read_parquet(TDE_PARQUET)
    df = df[df["NOM_ZONE"].isin(PATP_PAID.keys())]
    print(f"  {len(df)} PATP paid features")
    feats = []
    for _, row in df.iterrows():
        gj = row["geometry_json"]
        if not gj:
            continue
        try:
            geom = make_valid(shape(json.loads(gj)))
        except Exception:
            continue
        f = emit_feature(simplify_geom(geom), row.get("NOM_ZONE", ""), "PATP",
                         PATP_PAID.get(row["NOM_ZONE"], row["NOM_ZONE"]))
        if f:
            feats.append(f)
    return feats


def load_aires_protegees_paid():
    print(f"Loading aires protégées from {AP_REG_SHP} ...")
    gdf = gpd.read_file(AP_REG_SHP, engine="pyogrio")
    before = len(gdf)
    gdf = gdf[gdf["DESIG_GR"].isin(AP_PAID)]
    print(f"  {len(gdf)} / {before} match selected categories")
    print("  by category:")
    for cat, n in gdf["DESIG_GR"].value_counts().items():
        print(f"    {n:5}  {cat}")
    gdf = gdf.to_crs("EPSG:4326")
    feats = []
    for _, row in gdf.iterrows():
        geom = row.geometry
        if geom is None or geom.is_empty:
            continue
        try:
            geom = make_valid(geom)
        except Exception:
            pass
        f = emit_feature(simplify_geom(geom),
                         row.get("TOPONYME") or row.get("NOM") or "",
                         "Registre AP", row.get("DESIG_GR", ""))
        if f:
            feats.append(f)
    return feats


def main():
    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    feats = load_patp_paid() + load_aires_protegees_paid()
    print(f"Total paid features: {len(feats)}")
    fc = {"type": "FeatureCollection", "features": feats}
    with open(OUTPUT_PATH, "w") as f:
        json.dump(fc, f, separators=(",", ":"))
    size_mb = os.path.getsize(OUTPUT_PATH) / 1024 / 1024
    print(f"Wrote {OUTPUT_PATH} ({size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
