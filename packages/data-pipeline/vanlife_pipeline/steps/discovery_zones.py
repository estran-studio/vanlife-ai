"""Step: filter MTQ resource roads to those intersecting public lands AND
outside urban polygons. Output: <output>/discovery_zones.parquet then mirror
to <web>/discovery_zones.parquet for browser DuckDB consumption.
"""
from __future__ import annotations

import os
import shutil

import duckdb

from ..region import Region


def run(region: Region) -> None:
    db = duckdb.connect()
    db.execute("INSTALL spatial; LOAD spatial;")

    tde_parquet = str(region.output_dir / "quebec_tde.parquet")
    roads_parquet = str(region.output_dir / "quebec_roads.parquet")
    public_src = region.sources["public_lands"]
    admin_src = region.sources["admin_boundaries"]
    roads_src = region.sources["roads"]

    sda_munic = str(region.raw_dir / admin_src.archive / admin_src.shapefile)
    out_parquet = str(region.output_dir / "discovery_zones.parquet")

    name_col = public_src.columns.get("name", "NOM_ZONE")
    vocation_col = public_src.columns.get("vocation", "VOCATION")
    admin_type_col = admin_src.columns.get("type", "MUS_DE_IND")
    admin_filter = admin_src.extras.get("municipal_filter", "Municipalité")
    roads_class_col = roads_src.columns.get("class", "ClsRte")
    resource_prefix = (
        region.taxonomy.roads_resource_prefix
        or roads_src.extras.get("resource_road_filter", "Accès aux ressources")
    )

    free_values = []
    for entry in region.taxonomy.public_lands_free:
        if entry.source_field == vocation_col:
            free_values.extend(entry.values)
    if not free_values:
        free_values = ["Utilisation multiple", "Utilisation multiple modulée"]
    free_sql = ", ".join(f"'{v}'" for v in free_values)

    print("  Loading urban mask ...")
    db.execute(
        f"CREATE TABLE urban_mask AS SELECT geom FROM ST_Read('{sda_munic}') "
        f"WHERE {admin_type_col} = '{admin_filter}'"
    )

    print("  Joining roads × public lands ...")
    db.execute(
        f"""
        CREATE TABLE discovery_roads AS
        SELECT
            r.* EXCLUDE (geom),
            ST_GeomFromWKB(r.geom) AS road_geom,
            p.{name_col},
            p.{vocation_col}
        FROM '{roads_parquet}' r
        JOIN '{tde_parquet}' p ON ST_Intersects(
            ST_Transform(ST_GeomFromWKB(r.geom), '{region.roads_crs}', '{region.lands_crs}'),
            ST_GeomFromWKB(p.geom)
        )
        WHERE p.{vocation_col} IN ({free_sql})
          AND r.{roads_class_col} LIKE '{resource_prefix}%'
    """
    )

    print("  Excluding urban polygons ...")
    db.execute(
        f"""
        COPY (
            SELECT
                dr.* EXCLUDE (road_geom),
                ST_AsGeoJSON(ST_FlipCoordinates(ST_Transform(dr.road_geom,
                    '{region.roads_crs}', '{region.display_crs}'))) AS geometry_json
            FROM discovery_roads dr
            WHERE NOT EXISTS (
                SELECT 1 FROM urban_mask u
                WHERE ST_Intersects(ST_Transform(dr.road_geom, '{region.roads_crs}', '{region.admin_crs}'), u.geom)
            )
        ) TO '{out_parquet}' (FORMAT PARQUET);
    """
    )

    # Mirror to apps/web/static/data/<id>/ for browser DuckDB.
    web_path = str(region.web_data_dir / "discovery_zones.parquet")
    region.web_data_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(out_parquet, web_path)
    size = os.path.getsize(out_parquet) / 1024 / 1024
    print(f"  Wrote {out_parquet} + mirror ({size:.1f} MB)")
