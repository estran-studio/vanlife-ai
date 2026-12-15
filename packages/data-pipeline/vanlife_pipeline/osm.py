"""Readers for the region's OSM extract (the Geofabrik `.osm.pbf` that the
download step caches under `raw/`). Each reads one layer through GDAL's OSM
driver, filtered and clipped to a WGS84 bbox."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

import geopandas as gpd
import pyogrio

from .region import Region

BBox = tuple[float, float, float, float]


def pbf_path(region: Region) -> Path:
    src = region.sources["roads_osm"]
    path = region.raw_dir / (src.archive or "osm_pbf") / Path(urlsplit(src.url).path).name
    if not path.exists():
        raise FileNotFoundError(f"{path} missing — run the download step first")
    return path


def read_quarries(pbf: Path, bbox: BBox) -> gpd.GeoDataFrame:
    return pyogrio.read_dataframe(
        pbf,
        layer="multipolygons",
        columns=["osm_id", "osm_way_id", "name", "other_tags"],
        where="landuse = 'quarry'",
        bbox=bbox,
    )


def read_abandoned_rail(pbf: Path, bbox: BBox) -> gpd.GeoDataFrame:
    return pyogrio.read_dataframe(
        pbf,
        layer="lines",
        columns=["osm_id", "name", "railway", "other_tags"],
        where="railway IN ('abandoned', 'disused')",
        bbox=bbox,
    )


def read_buildings(pbf: Path, bbox: BBox) -> gpd.GeoDataFrame:
    """Every mapped building (polygon) with its `building` value."""
    return pyogrio.read_dataframe(
        pbf,
        layer="multipolygons",
        columns=["building"],
        where="building IS NOT NULL",
        bbox=bbox,
    )
