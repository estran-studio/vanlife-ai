"""Step: subtract municipal polygons from public-lands TDE polygons.

Mirrors what packages/data-pipeline/scripts/refine_public_lands.py used to do
for Quebec. Reads:
  <output>/quebec_tde.parquet
  <raw>/<sda_archive>/munic_s.shp
Writes:
  <output>/quebec_tde_refined.parquet

Geometries are simplified in a metric CRS (50 m tolerance) and coordinates
rounded to 4 decimals before being written. At zoom 7-12 with semi-transparent
fills these are visually indistinguishable from the raw polygons but ~5x
smaller on disk.
"""
from __future__ import annotations

import json
import os

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pyproj
from shapely.geometry import mapping, shape
from shapely.ops import transform, unary_union
from shapely.validation import make_valid

from ..region import Region


def _round_coords(obj, decimals: int):
    if isinstance(obj, list):
        return [_round_coords(v, decimals) for v in obj]
    if isinstance(obj, float):
        return round(obj, decimals)
    return obj


def run(region: Region) -> None:
    db = duckdb.connect()
    db.execute("INSTALL spatial; LOAD spatial;")

    tde_parquet = str(region.output_dir / "quebec_tde.parquet")
    refined_parquet = str(region.output_dir / "quebec_tde_refined.parquet")
    public_src = region.sources["public_lands"]
    admin_src = region.sources["admin_boundaries"]
    sda_munic = str(region.raw_dir / admin_src.archive / admin_src.shapefile)

    name_col = public_src.columns.get("name", "NOM_ZONE")
    vocation_col = public_src.columns.get("vocation", "VOCATION")
    region_admin_col = public_src.columns.get("region_admin", "NO_REG_ADM")
    admin_type_col = admin_src.columns.get("type", "MUS_DE_IND")
    admin_filter = admin_src.extras.get("municipal_filter", "Municipalité")

    free_values = []
    for entry in region.taxonomy.public_lands_free:
        if entry.source_field == vocation_col:
            free_values.extend(entry.values)
    if not free_values:
        # Sane default: keep everything if no taxonomy entry for free lands.
        free_values = ["Utilisation multiple", "Utilisation multiple modulée"]
    free_list_sql = ", ".join(f"'{v}'" for v in free_values)

    print(f"  Loading {admin_filter} polygons from {sda_munic} ...")
    munic_rows = db.execute(
        f"""
        SELECT ST_AsGeoJSON(geom) AS geom_json
        FROM ST_Read('{sda_munic}')
        WHERE {admin_type_col} = '{admin_filter}'
    """
    ).fetchall()
    print(f"    {len(munic_rows)} {admin_filter} features")

    munic_geoms = []
    for (gj,) in munic_rows:
        if not gj:
            continue
        try:
            geom = make_valid(shape(json.loads(gj)))
            if not geom.is_empty:
                munic_geoms.append(geom)
        except Exception:
            pass
    urban_union = make_valid(unary_union(munic_geoms))
    print(f"    Urban union built ({urban_union.geom_type})")

    print(f"  Loading public lands ({free_values}) from {tde_parquet} ...")
    tde_rows = db.execute(
        f"""
        SELECT {name_col}, {vocation_col}, {region_admin_col}, geometry_json
        FROM '{tde_parquet}'
        WHERE {vocation_col} IN ({free_list_sql})
          AND geometry_json IS NOT NULL
    """
    ).fetchall()
    print(f"    {len(tde_rows)} candidate features")

    cfg = region.step_config("refine_lands")
    simplify_m = cfg["simplify_tolerance_m"]
    coord_decimals = cfg["coord_decimals"]

    # Transformers between WGS84 (the geometry_json CRS) and the region's
    # metric CRS — simplification is meaningful in metres, not degrees.
    metric_crs = region.lands_crs or "EPSG:32198"
    to_metric = pyproj.Transformer.from_crs("EPSG:4326", metric_crs, always_xy=True).transform
    to_wgs = pyproj.Transformer.from_crs(metric_crs, "EPSG:4326", always_xy=True).transform

    print(f"  Subtracting urban polygons + simplifying ({simplify_m} m, {coord_decimals} decimals) ...")
    names, vocations, geom_jsons = [], [], []
    skipped = 0
    for i, (nom, vocation, _reg, geom_json) in enumerate(tde_rows):
        if i % 500 == 0:
            print(f"    {i}/{len(tde_rows)} ...")
        try:
            zone_geom = make_valid(shape(json.loads(geom_json)))
            diff = make_valid(zone_geom.difference(urban_union))
            if diff.is_empty:
                skipped += 1
                continue
            # simplify in metric, then back to WGS84 for storage
            metric = transform(to_metric, diff).simplify(simplify_m, preserve_topology=True)
            if metric.is_empty:
                skipped += 1
                continue
            wgs = transform(to_wgs, metric)
            geom_dict = mapping(wgs)
            geom_dict["coordinates"] = _round_coords(geom_dict.get("coordinates"), coord_decimals)
            names.append(nom)
            vocations.append(vocation)
            geom_jsons.append(json.dumps(geom_dict, separators=(",", ":")))
        except Exception:
            skipped += 1

    print(f"    kept {len(names)}, dropped {skipped}")

    # NO_REG_ADM dropped — never read by the web app.
    table = pa.table(
        {
            name_col: pa.array(names, type=pa.string()),
            vocation_col: pa.array(vocations, type=pa.string()),
            "geometry_json": pa.array(geom_jsons, type=pa.string()),
        }
    )
    pq.write_table(table, refined_parquet, compression="snappy")
    size = os.path.getsize(refined_parquet) / 1024 / 1024
    print(f"  Wrote {refined_parquet} ({size:.1f} MB)")

    # Mirror into the web app's static dir so the browser DuckDB can fetch it.
    import shutil
    region.web_data_dir.mkdir(parents=True, exist_ok=True)
    web_path = str(region.web_data_dir / "quebec_tde_refined.parquet")
    shutil.copy2(refined_parquet, web_path)
    print(f"  Mirrored → {web_path}")
