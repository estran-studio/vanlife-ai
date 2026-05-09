import duckdb
import json
import os
import requests
import zipfile

import geopandas as gpd
import pyarrow as pa
import pyarrow.parquet as pq
from shapely.geometry import mapping

# URLs officielles Données Québec
TDE_URL = "https://diffusion.mern.gouv.qc.ca/Diffusion/RGQ/Vectoriel/Theme/Local/PATP/SHP/PATP_Affectation.zip"
ROADS_URL = "https://diffusion.mern.gouv.qc.ca/Diffusion/RGQ/Vectoriel/Carte_Topo/Local/AQReseau/ESRI(SHP)/AQreseau_SHP.zip"
SDA_URL = "https://diffusion.mern.gouv.qc.ca/diffusion/RGQ/Vectoriel/Theme/Local/SDA_20k/SHP/SDA.shp.zip"
# Registre des aires protégées (parcs nationaux Qc + Canada, réserves écologiques, etc.)
AIRES_URL = "https://stqc380donopppdtce01.blob.core.windows.net/donnees-ouvertes/Registre_aires_protegees/registre_aires_prot.zip"

RAW_DIR = "packages/data-pipeline/raw"
OUTPUT_DIR = "packages/data-pipeline/output"

def setup_dirs():
    os.makedirs(RAW_DIR, exist_ok=True)
    os.makedirs(OUTPUT_DIR, exist_ok=True)

def download_and_extract(url, name):
    target_zip = os.path.join(RAW_DIR, f"{name}.zip")
    extract_path = os.path.join(RAW_DIR, name)
    
    # Headers to mimic a browser (avoid 403)
    headers = {
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    }

    if not os.path.exists(target_zip):
        print(f"Téléchargement de {name}...")
        r = requests.get(url, stream=True, headers=headers)
        r.raise_for_status() # Check for errors
        with open(target_zip, 'wb') as f:
            for chunk in r.iter_content(chunk_size=1024*1024):
                f.write(chunk)
    
    if not os.path.exists(extract_path):
        print(f"Extraction de {name}...")
        with zipfile.ZipFile(target_zip, 'r') as zip_ref:
            zip_ref.extractall(extract_path)
    
    return extract_path

def convert_shp_to_parquet(shp_path, parquet_path, target_crs='EPSG:4326', encoding=None):
    """Read a shapefile and write Parquet with both a WKB `geom` (source CRS)
    and a `geometry_json` (target CRS, WGS84) column.

    Uses geopandas/pyogrio so dbf encoding is handled before strings reach Parquet
    (avoids the invalid-UTF-8 trap that DuckDB ST_Read + ENCODING=... falls into).
    Both geometry encodings are kept because downstream scripts vary:
    refine_public_lands.py reads `geometry_json`, generate_road_zones.py reads `geom`.
    """
    name = os.path.basename(shp_path)
    print(f"Conversion de {name} -> {os.path.basename(parquet_path)}...")
    read_kwargs = {'engine': 'pyogrio'}
    if encoding:
        read_kwargs['encoding'] = encoding
    gdf = gpd.read_file(shp_path, **read_kwargs)
    # WKB in source CRS for downstream metric-space ops (buffering etc.).
    geom_wkb = gdf.geometry.apply(lambda g: g.wkb if g is not None else None)
    # GeoJSON in target CRS for browser/visualization use.
    gdf_wgs = gdf.to_crs(target_crs)
    geometry_json = gdf_wgs.geometry.apply(lambda g: json.dumps(mapping(g)) if g is not None else None)
    df = gdf_wgs.drop(columns=[gdf_wgs.geometry.name])
    df['geom'] = geom_wkb.values
    df['geometry_json'] = geometry_json.values
    table = pa.Table.from_pandas(df, preserve_index=False)
    pq.write_table(table, parquet_path, compression='snappy')


def run_pipeline():
    setup_dirs()

    # 1. Download
    tde_path = download_and_extract(TDE_URL, "tde")
    roads_path = download_and_extract(ROADS_URL, "roads")
    sda_path = download_and_extract(SDA_URL, "sda")
    # Aires protégées — consumed by generate_paid_zones.py (no parquet step needed).
    download_and_extract(AIRES_URL, "aires_protegees")

    # Extraction du nom du fichier SHP
    tde_shp = "Affectation_s.shp"
    roads_shp = "AQ_ROUTES.shp"

    # SDA contient les frontières administratives ; munic_s.shp est consommé directement
    # par refine_public_lands.py. Aucun fichier 'domaine_etat' n'est présent dans le zip
    # SDA actuel — l'étape LTDE est ignorée (les scripts en aval ne s'en servent pas).
    sda_files = os.listdir(sda_path)
    ltde_match = [f for f in sda_files if 'domaine_etat' in f.lower() and f.endswith('.shp')]

    tde_full_path = os.path.join(tde_path, tde_shp)
    roads_full_path = os.path.join(roads_path, roads_shp)

    # Use geopandas + pyogrio for shapefile reads — auto-handles encoding so
    # downstream Parquet readers don't choke on non-UTF-8 string columns.
    convert_shp_to_parquet(
        tde_full_path,
        os.path.join(OUTPUT_DIR, 'quebec_tde.parquet'),
        target_crs='EPSG:4326',
        encoding='cp850',
    )

    if ltde_match:
        sda_shp = ltde_match[0]
        sda_full_path = os.path.join(sda_path, sda_shp)
        convert_shp_to_parquet(
            sda_full_path,
            os.path.join(OUTPUT_DIR, 'quebec_ltde.parquet'),
            target_crs='EPSG:4326',
            encoding='cp850',
        )
    else:
        print("Aucune couche LTDE trouvée dans le zip SDA — étape ignorée (non requise en aval).")

    convert_shp_to_parquet(
        roads_full_path,
        os.path.join(OUTPUT_DIR, 'quebec_roads.parquet'),
        target_crs='EPSG:4326',
        encoding=None,  # AQ_ROUTES has UTF-8 .cpg
    )

    print(f"Pipeline terminé. Fichiers disponibles dans {OUTPUT_DIR}")


if __name__ == "__main__":
    run_pipeline()

