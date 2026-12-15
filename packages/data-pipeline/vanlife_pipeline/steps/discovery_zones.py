"""Step: filter MTQ resource roads to those intersecting public lands AND
outside urban polygons. Output: <output>/discovery_zones.parquet (the `tiles`
step cuts it into the map's roads layer).
"""
from __future__ import annotations

import os

import duckdb

from ..region import Region


def run(region: Region) -> None:
    db = duckdb.connect()
    db.execute("INSTALL spatial; LOAD spatial;")

    tde_parquet = str(region.output_dir / "quebec_tde.parquet")
    public_src = region.sources["public_lands"]
    admin_src = region.sources["admin_boundaries"]

    # Prefer the OSM-derived parquet (already filtered to drivable highway
    # types at download). Fall back to AQréseau, which needs a class filter.
    osm_roads = region.output_dir / "quebec_roads_osm.parquet"
    aq_roads = region.output_dir / "quebec_roads.parquet"
    if osm_roads.exists():
        roads_parquet = str(osm_roads)
        roads_class_filter_sql = "TRUE"   # no per-row filter
        print(f"  roads source: {osm_roads.name} (osm — no class filter)")
    elif aq_roads.exists():
        roads_parquet = str(aq_roads)
        roads_src = region.sources.get("roads")
        roads_class_col = (roads_src.columns.get("class") if roads_src else None) or "ClsRte"
        resource_prefix = (
            region.taxonomy.roads_resource_prefix
            or (roads_src.extras.get("resource_road_filter") if roads_src else None)
            or "Accès aux ressources"
        )
        roads_class_filter_sql = f"r.{roads_class_col} LIKE '{resource_prefix}%'"
        print(f"  roads source: {aq_roads.name} (shapefile — filter on {roads_class_col})")
    else:
        raise FileNotFoundError(
            f"No roads parquet found — expected {osm_roads} or {aq_roads}. "
            "Run download step first."
        )

    sda_munic = str(region.raw_dir / admin_src.archive / admin_src.shapefile)
    out_parquet = str(region.output_dir / "discovery_zones.parquet")

    name_col = public_src.columns.get("name", "NOM_ZONE")
    vocation_col = public_src.columns.get("vocation", "VOCATION")
    admin_type_col = admin_src.columns.get("type", "MUS_DE_IND")
    admin_filter = admin_src.extras.get("municipal_filter", "Municipalité")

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

    # The COPY below adds its own `geometry_json` column from ST_AsGeoJSON,
    # so exclude any pre-existing one from the source parquet to avoid a
    # duplicate column at write time.
    print("  Joining roads × public lands ...")
    db.execute(
        f"""
        CREATE TABLE discovery_roads AS
        SELECT
            r.* EXCLUDE (geom, geometry_json),
            ST_GeomFromWKB(r.geom) AS road_geom,
            p.{name_col},
            p.{vocation_col}
        FROM '{roads_parquet}' r
        JOIN '{tde_parquet}' p ON ST_Intersects(
            ST_Transform(ST_GeomFromWKB(r.geom), '{region.roads_crs}', '{region.lands_crs}'),
            ST_GeomFromWKB(p.geom)
        )
        WHERE p.{vocation_col} IN ({free_sql})
          AND ({roads_class_filter_sql})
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
                -- always_xy: a geographic target CRS otherwise comes back (lat, lon)
                -- while ST_Read gives the municipalities as (lon, lat), and nothing
                -- ever intersects — the urban exclusion silently did nothing.
                WHERE ST_Intersects(
                    ST_Transform(dr.road_geom, '{region.roads_crs}', '{region.admin_crs}',
                                 always_xy := true),
                    u.geom)
            )
        ) TO '{out_parquet}' (FORMAT PARQUET);
    """
    )

    size = os.path.getsize(out_parquet) / 1024 / 1024
    print(f"  Wrote {out_parquet} ({size:.1f} MB)")
