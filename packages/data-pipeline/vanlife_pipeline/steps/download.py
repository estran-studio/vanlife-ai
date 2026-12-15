"""Step: download every source declared in regions/<id>/sources.yaml,
extract its archive, and (for shapefiles upstream of other steps) convert
to GeoParquet under <output_dir>/.

Source types:
  - "shapefile" (default): zip download → extract → shapefile → parquet
  - "pbf":                 Geofabrik .osm.pbf extract → roads parquet

Sources can declare `fallback_for: <other_source>` — they're only attempted
if the primary's parquet output is missing after the first pass. Used for
roads: OSM (Geofabrik extract) is primary, AQréseau (or equivalent) is fallback.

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
from collections.abc import Sequence

import geopandas as gpd
import pyarrow as pa
import pyarrow.parquet as pq
import pyogrio
import requests
import shapely
from shapely.geometry import mapping

from ..region import Region, Source, SourceType

# Sources that produce a parquet alongside their raw shapefile (consumed
# downstream by refine_lands / road_zones / discovery_zones).
PARQUET_SOURCES = {"public_lands": "quebec_tde.parquet", "roads": "quebec_roads.parquet"}

# Convention: the OSM roads source's parquet output. Pipeline
# steps prefer this over the shapefile-derived `quebec_roads.parquet` if it
# exists (much denser coverage of forestry/track roads).
OSM_ROADS_PARQUET = "quebec_roads_osm.parquet"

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


def _read_pbf_roads(
    pbf_path: str,
    highway_types: list[str],
    bbox: Sequence[float],
    target_crs: str,
) -> pa.Table:
    """Read the `lines` layer of an OSM extract (GDAL OSM driver, via pyogrio),
    keep the requested highway classes inside `bbox`, and return the roads
    parquet schema: `geom` = WKB in `target_crs`, `geometry_json` = WGS84.
    """
    types = ", ".join(f"'{t}'" for t in highway_types)
    gdf = pyogrio.read_dataframe(
        pbf_path,
        layer="lines",
        columns=["osm_id", "highway", "name"],
        where=f"highway IN ({types})",
        bbox=tuple(bbox),
    )
    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].drop_duplicates("osm_id")
    gdf_metric = gdf.to_crs(target_crs)
    return pa.table(
        {
            "osm_id": pa.array(gdf["osm_id"].astype("int64"), type=pa.int64()),
            "highway": pa.array(gdf["highway"].fillna(""), type=pa.string()),
            "name": pa.array(gdf["name"].fillna(""), type=pa.string()),
            "geom": pa.array(shapely.to_wkb(gdf_metric.geometry.values), type=pa.binary()),
            "geometry_json": pa.array(
                shapely.to_geojson(gdf.geometry.values), type=pa.string()
            ),
        }
    )


def _download_pbf(name: str, source: Source, region: Region) -> bool:
    """Download a Geofabrik `.osm.pbf` extract (cached under raw/<archive>/) and
    convert its highways into the roads parquet.

    Replaces the Overpass downloader: an extract is dated, reproducible, one
    HTTP request, and cannot get the build IP-banned.

    Returns True if the parquet exists afterwards.

    Tunables (via source.extras in sources.yaml):
      highway_types:    list[str], default ["track","unclassified","tertiary"]
      output_basename:  str, default OSM_ROADS_PARQUET stem
    """
    highway_types = source.extras.get("highway_types", ["track", "unclassified", "tertiary"])
    output_basename = source.extras.get("output_basename") or OSM_ROADS_PARQUET.removesuffix(
        ".parquet"
    )
    parquet_path = region.output_dir / f"{output_basename}.parquet"
    if parquet_path.exists():
        print(f"  parquet already present: {parquet_path.name}")
        return True

    pbf_dir = region.raw_dir / (source.archive or "osm_pbf")
    pbf_dir.mkdir(parents=True, exist_ok=True)
    pbf_path = pbf_dir / os.path.basename(source.url)
    _download(source.url, str(pbf_path))

    print(f"  Reading highways {highway_types} from {pbf_path.name} (slow: full-file scan)")
    table = _read_pbf_roads(
        str(pbf_path), highway_types, region.bbox, source.crs or region.roads_crs
    )
    if table.num_rows == 0:
        print("  No ways read — leaving parquet absent")
        return False
    region.output_dir.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, parquet_path, compression="snappy")
    size_mb = parquet_path.stat().st_size / 1024 / 1024
    print(f"  wrote {parquet_path.name} — {table.num_rows:,} ways, {size_mb:.1f} MB")
    return True


def _download_shapefile(name: str, source: Source, region: Region) -> None:
    """Classic path: zip download → extract → optional parquet conversion."""
    zip_path = str(region.raw_dir / f"{source.archive}.zip")
    extract_dir = str(region.raw_dir / source.archive)
    _download(source.url, zip_path)
    _extract(zip_path, extract_dir)
    print(f"    extracted → {extract_dir}")

    parquet_name = PARQUET_SOURCES.get(name)
    if not parquet_name:
        return
    shp_full = os.path.join(extract_dir, source.shapefile)
    parquet_full = str(region.output_dir / parquet_name)
    if os.path.exists(parquet_full):
        print(f"    parquet already present: {parquet_name}")
        return
    if not os.path.exists(shp_full):
        print(f"    skip parquet — shapefile missing: {shp_full}")
        return
    _shp_to_parquet(shp_full, parquet_full, source.encoding)


def _primary_succeeded(primary_name: str, region: Region) -> bool:
    """Did the primary source produce its expected output?"""
    primary = region.sources.get(primary_name)
    if primary is None:
        return False
    if primary.type == SourceType.PBF.value:
        basename = primary.extras.get("output_basename") or OSM_ROADS_PARQUET.removesuffix(".parquet")
        return (region.output_dir / f"{basename}.parquet").exists()
    parquet_name = PARQUET_SOURCES.get(primary_name)
    if parquet_name:
        return (region.output_dir / parquet_name).exists()
    # No downstream parquet expected — succeed if extracted dir exists.
    return (region.raw_dir / primary.archive).exists()


def _dispatch(name: str, source: Source, region: Region) -> bool:
    """Route a source to its downloader. Returns True on success.

    An unimplemented-but-declared type fails loudly here rather than falling
    through to the shapefile path, where a .osm.pbf would be handed to a zip
    extractor and the error would name the wrong thing.
    """
    if source.type == SourceType.PBF.value:
        return _download_pbf(name, source, region)
    if source.type == SourceType.SHAPEFILE.value:
        _download_shapefile(name, source, region)
        return True
    raise NotImplementedError(
        f"[{name}] source type {source.type!r} is declared in sources.yaml but "
        f"its downloader is not built yet (milestone 002)."
    )


def run(region: Region) -> None:
    # Two passes so fallbacks can short-circuit when the primary succeeded.
    primaries = {n: s for n, s in region.sources.items() if not s.fallback_for}
    fallbacks = {n: s for n, s in region.sources.items() if s.fallback_for}

    for name, source in primaries.items():
        print(f"[{name}] type={source.type}")
        if not _dispatch(name, source, region):
            print(f"  primary {name} failed — fallbacks may be tried")

    for name, source in fallbacks.items():
        primary_name = source.fallback_for
        assert primary_name is not None  # `fallbacks` only holds sources that declare it
        if _primary_succeeded(primary_name, region):
            print(f"[{name}] skip — primary {primary_name} succeeded")
            continue
        print(f"[{name}] type={source.type} (fallback for {primary_name})")
        _dispatch(name, source, region)
