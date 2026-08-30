"""Step: download every source declared in regions/<id>/sources.yaml,
extract its archive, and (for shapefiles upstream of other steps) convert
to GeoParquet under <output_dir>/.

Source types:
  - "shapefile" (default): zip download → extract → shapefile → parquet
  - "overpass":            tiled OSM Overpass queries → parquet

Sources can declare `fallback_for: <other_source>` — they're only attempted
if the primary's parquet output is missing after the first pass. Used for
roads: OSM via Overpass is primary, AQréseau (or equivalent) is fallback.

The Parquet output preserves both:
  - `geom`           = WKB in the source CRS (used by metric-space ops)
  - `geometry_json`  = GeoJSON string in WGS84 (used by browser readers)
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import time
import zipfile

import geopandas as gpd
import pyarrow as pa
import pyarrow.parquet as pq
import pyproj
import requests
from shapely.geometry import LineString, mapping
from shapely.ops import transform as shp_transform

from ..region import Region, Source, SourceType

# Sources that produce a parquet alongside their raw shapefile (consumed
# downstream by refine_lands / road_zones / discovery_zones).
PARQUET_SOURCES = {"public_lands": "quebec_tde.parquet", "roads": "quebec_roads.parquet"}

# Convention: the OSM-via-Overpass roads source's parquet output. Pipeline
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


_OVERPASS_HEADERS = {
    # Overpass blocks browser-like UAs with HTTP 406. Use a tool identifier.
    "User-Agent": "vanlife-pipeline/0.1 (+https://github.com/estran-studio/vanlife-ai)",
    "Accept": "application/json",
}


def _overpass_query(overpass_url: str, query: str, timeout: int = 200) -> bytes | None:
    """One Overpass GET (matches the form Overpass mirrors all accept).
    Returns response bytes or None on failure.
    """
    try:
        r = requests.get(
            overpass_url, params={"data": query}, timeout=timeout, headers=_OVERPASS_HEADERS
        )
        if r.status_code == 200:
            return r.content
        print(f"      HTTP {r.status_code}: {r.text[:200]}")
        return None
    except Exception as exc:
        print(f"      request failed: {exc}")
        return None


def _download_overpass(name: str, source: Source, region: Region) -> bool:
    """Tile region.bbox into N×M cells, query OSM Overpass per tile (with
    on-disk JSON cache for resumability), aggregate ways into a parquet
    matching the same `geom` (WKB in metric CRS) + `geometry_json` (WGS84)
    schema used elsewhere.

    Returns True if a parquet was produced (or already existed), False if
    every tile failed — the caller then knows to attempt a fallback source.

    Tunables (via source.extras in sources.yaml):
      highway_filter:     list[str], default ["track","unclassified","service","tertiary"]
      tile_size_deg:      float, default 2.0  (smaller = more reliable tiles, more queries)
      request_delay_s:    float, default 1.5  (politeness gap between Overpass calls)
      output_basename:    str,   default      (defaults to OSM_ROADS_PARQUET stem)
    """
    overpass_url = source.url or "https://overpass-api.de/api/interpreter"
    highway_filter = source.extras.get(
        "highway_filter", ["track", "unclassified", "service", "tertiary"]
    )
    tile_deg = float(source.extras.get("tile_size_deg", 2.0))
    delay_s = float(source.extras.get("request_delay_s", 1.5))
    output_basename = source.extras.get("output_basename") or OSM_ROADS_PARQUET.removesuffix(".parquet")

    parquet_path = region.output_dir / f"{output_basename}.parquet"
    if parquet_path.exists():
        print(f"  parquet already present: {parquet_path.name}")
        return True

    cache_dir = region.raw_dir / (source.archive or "osm_tiles")
    cache_dir.mkdir(parents=True, exist_ok=True)

    w, s, e, n = region.bbox
    cols = math.ceil((e - w) / tile_deg)
    rows = math.ceil((n - s) / tile_deg)
    filter_re = "|".join(highway_filter)
    print(
        f"  Overpass tiles: {cols}×{rows}={cols * rows} of {tile_deg}°, "
        f"filter=highway~^({filter_re})$"
    )

    fetched = cached = failed = 0
    for i in range(rows):
        for j in range(cols):
            tile_s = s + i * tile_deg
            tile_w = w + j * tile_deg
            tile_n = min(s + (i + 1) * tile_deg, n)
            tile_e = min(w + (j + 1) * tile_deg, e)
            tile_path = cache_dir / f"tile_{i:03d}_{j:03d}.json"
            if tile_path.exists() and tile_path.stat().st_size > 100:
                cached += 1
                continue
            query = (
                f"[out:json][timeout:180];"
                f'(way[highway~"^({filter_re})$"]'
                f"({tile_s},{tile_w},{tile_n},{tile_e}););"
                f"out geom;"
            )
            ok = False
            for attempt in range(3):
                payload = _overpass_query(overpass_url, query)
                if payload is not None:
                    tile_path.write_bytes(payload)
                    ok = True
                    break
                time.sleep((2 ** attempt) * delay_s)
            if ok:
                fetched += 1
            else:
                failed += 1
            time.sleep(delay_s)
        print(
            f"    row {i + 1}/{rows} done · fetched={fetched} cached={cached} failed={failed}"
        )

    if fetched == 0 and cached == 0:
        print("  ALL TILES FAILED — overpass downloader returning False")
        return False

    # Aggregate every tile JSON into a single parquet; dedupe by OSM way id
    # because ways at tile boundaries appear in adjacent tiles with full geom.
    print(f"  Aggregating {fetched + cached} tile JSON files → {parquet_path.name}")
    target_crs = source.crs or region.roads_crs
    to_metric = pyproj.Transformer.from_crs("EPSG:4326", target_crs, always_xy=True).transform
    osm_ids: list[int] = []
    highways: list[str] = []
    names: list[str] = []
    geom_wkbs: list[bytes] = []
    geometry_jsons: list[str] = []
    seen: set[int] = set()
    for tp in sorted(cache_dir.glob("tile_*.json")):
        try:
            data = json.loads(tp.read_text())
        except Exception:
            continue
        for el in data.get("elements", []):
            if el.get("type") != "way":
                continue
            osm_id = el.get("id")
            if osm_id is None or osm_id in seen:
                continue
            geom = el.get("geometry") or []
            if len(geom) < 2:
                continue
            try:
                line_wgs = LineString([(p["lon"], p["lat"]) for p in geom])
                line_metric = shp_transform(to_metric, line_wgs)
            except Exception:
                continue
            seen.add(osm_id)
            tags = el.get("tags") or {}
            osm_ids.append(int(osm_id))
            highways.append(tags.get("highway") or "")
            names.append(tags.get("name") or "")
            geom_wkbs.append(line_metric.wkb)
            geometry_jsons.append(json.dumps(mapping(line_wgs), separators=(",", ":")))

    if not osm_ids:
        print("  No ways aggregated — leaving parquet absent")
        return False

    table = pa.table(
        {
            "osm_id": pa.array(osm_ids, type=pa.int64()),
            "highway": pa.array(highways, type=pa.string()),
            "name": pa.array(names, type=pa.string()),
            "geom": pa.array(geom_wkbs, type=pa.binary()),
            "geometry_json": pa.array(geometry_jsons, type=pa.string()),
        }
    )
    region.output_dir.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, parquet_path, compression="snappy")
    size_mb = parquet_path.stat().st_size / 1024 / 1024
    print(f"  wrote {parquet_path.name} — {len(osm_ids):,} ways, {size_mb:.1f} MB")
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
    if primary.type == "overpass":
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
    if source.type == SourceType.OVERPASS.value:
        return _download_overpass(name, source, region)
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
        if _primary_succeeded(primary_name, region):
            print(f"[{name}] skip — primary {primary_name} succeeded")
            continue
        print(f"[{name}] type={source.type} (fallback for {primary_name})")
        _dispatch(name, source, region)
