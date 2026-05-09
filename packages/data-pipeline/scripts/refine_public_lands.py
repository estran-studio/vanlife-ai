import duckdb
import json
import os
import pyarrow as pa
import pyarrow.parquet as pq
from shapely.geometry import shape, mapping
from shapely.ops import unary_union
from shapely.validation import make_valid

OUTPUT_DIR = "packages/data-pipeline/output"
RAW_DIR = "packages/data-pipeline/raw"

def refine_public_lands():
    db = duckdb.connect()
    db.execute("INSTALL spatial; LOAD spatial;")

    tde_parquet = os.path.join(OUTPUT_DIR, 'quebec_tde.parquet')
    sda_munic = os.path.join(RAW_DIR, 'sda', 'munic_s.shp')
    refined_parquet = os.path.join(OUTPUT_DIR, 'quebec_tde_refined.parquet')

    # Build municipality union with Shapely (avoids DuckDB OOM on complex spatial ops).
    # SDA geom is EPSG:4269 (NAD83) ≈ EPSG:4326 numerically.
    print("Chargement des zones municipales (SDA)...")
    munic_rows = db.execute(f"""
        SELECT ST_AsGeoJSON(geom) AS geom_json
        FROM ST_Read('{sda_munic}')
        WHERE MUS_DE_IND = 'Municipalité'
    """).fetchall()
    print(f"  {len(munic_rows)} municipalités trouvées")

    munic_geoms = []
    for (gj,) in munic_rows:
        if gj:
            try:
                geom = make_valid(shape(json.loads(gj)))
                if not geom.is_empty:
                    munic_geoms.append(geom)
            except Exception:
                pass
    urban_union = make_valid(unary_union(munic_geoms))
    print(f"  Union municipale créée (type: {urban_union.geom_type})")

    # Load only needed columns from TDE (skip the heavy binary geom column).
    print("Chargement des zones TDE (utilisation multiple)...")
    tde_rows = db.execute(f"""
        SELECT NOM_ZONE, VOCATION, NO_REG_ADM, geometry_json
        FROM '{tde_parquet}'
        WHERE VOCATION IN ('Utilisation multiple', 'Utilisation multiple modulée')
          AND geometry_json IS NOT NULL
    """).fetchall()
    print(f"  {len(tde_rows)} zones chargées")

    # Subtract municipality union from each zone using Shapely.
    print("Soustraction des municipalités...")
    nom_zones, vocations, reg_admins, geom_jsons = [], [], [], []
    skip = 0
    for i, (nom_zone, vocation, no_reg_adm, geom_json) in enumerate(tde_rows):
        if i % 500 == 0:
            print(f"  {i}/{len(tde_rows)} zones traitées...")
        try:
            zone_geom = make_valid(shape(json.loads(geom_json)))
            result = zone_geom.difference(urban_union)
            result = make_valid(result)
            if result.is_empty:
                skip += 1
                continue
            nom_zones.append(nom_zone)
            vocations.append(vocation)
            reg_admins.append(no_reg_adm)
            geom_jsons.append(json.dumps(mapping(result)))
        except Exception as e:
            skip += 1

    print(f"  {len(nom_zones)} zones conservées, {skip} vides/erreurs ignorées")

    # Write output parquet with pyarrow.
    table = pa.table({
        'NOM_ZONE': pa.array(nom_zones, type=pa.string()),
        'VOCATION': pa.array(vocations, type=pa.string()),
        'NO_REG_ADM': pa.array(reg_admins, type=pa.string()),
        'geometry_json': pa.array(geom_jsons, type=pa.string()),
    })
    pq.write_table(table, refined_parquet, compression='snappy')
    size_mb = os.path.getsize(refined_parquet) / 1024 / 1024
    print(f"Terres publiques raffinées : {len(nom_zones)} zones → {refined_parquet} ({size_mb:.1f} MB)")

if __name__ == "__main__":
    refine_public_lands()
