"""Step: download every source declared in regions/<id>/sources.yaml,
extract its archive, and (for shapefiles upstream of other steps) convert
to GeoParquet under <output_dir>/.

Some MERN endpoints return empty bodies for `requests.get(stream=True)` (HTTP/2
quirk we hit in the rebuild). Falls back to curl when the streamed download
returns < 1 KB.

The Parquet output preserves both:
  - `geom`           = WKB in the source CRS (used by metric-space ops)
  - `geometry_json`  = GeoJSON string in WGS84 (used by browser readers)
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import zipfile

import geopandas as gpd
import pyarrow as pa
import pyarrow.parquet as pq
import requests
from shapely.geometry import mapping

from ..region import Region

# Sources that produce a parquet alongside their raw shapefile (consumed
# downstream by refine_lands / road_zones / discovery_zones).
PARQUET_SOURCES = {"public_lands": "quebec_tde.parquet", "roads": "quebec_roads.parquet"}

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
HEADERS = {"User-Agent": UA}


def _download_with_requests(url: str, dest: str) -> bool:
    try:
        r = requests.get(url, stream=True, headers=HEADERS, timeout=300)
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 1024):
                f.write(chunk)
        return os.path.getsize(dest) > 1024
    except Exception as exc:
        print(f"  requests.get failed: {exc}")
        return False


def _download_with_curl(url: str, dest: str) -> bool:
    if not shutil.which("curl"):
        return False
    cmd = ["curl", "-sLA", UA, "-o", dest, "--max-time", "600", url]
    rc = subprocess.run(cmd, check=False).returncode
    return rc == 0 and os.path.getsize(dest) > 1024


def _download(url: str, dest: str) -> None:
    print(f"  → {url}")
    if os.path.exists(dest) and os.path.getsize(dest) > 1024:
        print(f"    already present ({os.path.getsize(dest) / 1024 / 1024:.1f} MB)")
        return
    if not _download_with_requests(url, dest):
        if not _download_with_curl(url, dest):
            raise RuntimeError(f"All download paths failed for {url}")
    print(f"    saved {os.path.getsize(dest) / 1024 / 1024:.1f} MB")


def _extract(zip_path: str, target_dir: str) -> None:
    if os.path.exists(target_dir) and os.listdir(target_dir):
        return
    os.makedirs(target_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as z:
        z.extractall(target_dir)


def _shp_to_parquet(shp_path: str, parquet_path: str, encoding: str | None) -> None:
    """Read shapefile via geopandas/pyogrio (handles encoding properly,
    avoiding the invalid-UTF-8 trap of DuckDB ST_Read), reproject to WGS84,
    write Parquet with WKB `geom` (source CRS) and `geometry_json` (WGS84).
    """
    print(f"  ⇒ {os.path.basename(parquet_path)}")
    read_kwargs = {"engine": "pyogrio"}
    if encoding:
        read_kwargs["encoding"] = encoding
    gdf = gpd.read_file(shp_path, **read_kwargs)
    geom_wkb = gdf.geometry.apply(lambda g: g.wkb if g is not None else None)
    gdf_wgs = gdf.to_crs("EPSG:4326")
    geometry_json = gdf_wgs.geometry.apply(
        lambda g: json.dumps(mapping(g)) if g is not None else None
    )
    df = gdf_wgs.drop(columns=[gdf_wgs.geometry.name])
    df["geom"] = geom_wkb.values
    df["geometry_json"] = geometry_json.values
    table = pa.Table.from_pandas(df, preserve_index=False)
    pq.write_table(table, parquet_path, compression="snappy")


def run(region: Region) -> None:
    for name, source in region.sources.items():
        print(f"[{name}]")
        zip_path = str(region.raw_dir / f"{source.archive}.zip")
        extract_dir = str(region.raw_dir / source.archive)
        _download(source.url, zip_path)
        _extract(zip_path, extract_dir)
        print(f"    extracted → {extract_dir}")

        # Convert canonical shapefile → parquet for sources used downstream.
        parquet_name = PARQUET_SOURCES.get(name)
        if not parquet_name:
            continue
        shp_full = os.path.join(extract_dir, source.shapefile)
        parquet_full = str(region.output_dir / parquet_name)
        if os.path.exists(parquet_full):
            print(f"    parquet already present: {parquet_name}")
            continue
        if not os.path.exists(shp_full):
            print(f"    skip parquet — shapefile missing: {shp_full}")
            continue
        _shp_to_parquet(shp_full, parquet_full, source.encoding)
