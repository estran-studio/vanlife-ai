import duckdb
import os

OUTPUT_DIR = "packages/data-pipeline/output"
RAW_DIR = "packages/data-pipeline/raw"

def create_discovery_zones():
    db = duckdb.connect()
    db.execute("INSTALL spatial; LOAD spatial;")
    
    tde_parquet = os.path.join(OUTPUT_DIR, 'quebec_tde.parquet')
    roads_parquet = os.path.join(OUTPUT_DIR, 'quebec_roads.parquet')
    sda_munic = os.path.join(RAW_DIR, 'sda', 'munic_s.shp')
    discovery_parquet = os.path.join(OUTPUT_DIR, 'discovery_zones.parquet')

    print("Identification des zones urbaines à exclure...")
    db.execute(f"CREATE TABLE urban_mask AS SELECT geom FROM ST_Read('{sda_munic}') WHERE MUS_DE_IND = 'Municipalité'")

    print("Calcul des zones de découverte (Routes forestières + Hors-villes + Terres Publiques)...")
    
    # On filtre les routes:
    # 1. Classe 'Accès aux ressources'
    # 2. Intersectent les Terres Publiques (PATP)
    # 3. N'intersectent PAS les zones urbaines (Municipalités)
    
    # Note: r.geom and p.geom are stored as WKB BLOB in the upstream parquets,
    # so they need ST_GeomFromWKB to be treated as GEOMETRY by DuckDB.
    db.execute(f"""
        CREATE TABLE discovery_roads AS
        SELECT
            r.* EXCLUDE (geom),
            ST_GeomFromWKB(r.geom) AS road_geom,
            p.NOM_ZONE,
            p.VOCATION
        FROM '{roads_parquet}' r
        JOIN '{tde_parquet}' p ON ST_Intersects(
            ST_Transform(ST_GeomFromWKB(r.geom), 'EPSG:3798', 'EPSG:32198'),
            ST_GeomFromWKB(p.geom)
        )
        WHERE (p.VOCATION = 'Utilisation multiple' OR p.VOCATION = 'Utilisation multiple modulée')
          AND r.ClsRte LIKE 'Accès aux ressources%'
    """)

    print("Filtrage final : Exclusion des zones résidentielles...")
    db.execute(f"""
        COPY (
            SELECT
                dr.* EXCLUDE (road_geom),
                ST_AsGeoJSON(ST_FlipCoordinates(ST_Transform(dr.road_geom, 'EPSG:3798', 'EPSG:4326'))) as geometry_json
            FROM discovery_roads dr
            WHERE NOT EXISTS (
                SELECT 1 FROM urban_mask u
                WHERE ST_Intersects(ST_Transform(dr.road_geom, 'EPSG:3798', 'EPSG:4269'), u.geom)
            )
        ) TO '{discovery_parquet}' (FORMAT PARQUET);
    """)

    print(f"Zones de découverte ultra-raffinées créées : {discovery_parquet}")

if __name__ == "__main__":
    create_discovery_zones()

