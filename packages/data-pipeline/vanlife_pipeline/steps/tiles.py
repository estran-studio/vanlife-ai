"""Step: cut the map's vector layers into PMTiles archives under <web>/.

The map fetches only the tiles in view (HTTP Range requests into one static
file per layer) instead of downloading whole-region files and decoding them in
the browser. `regions/<id>/layers.yaml` points the map at these archives.

    archive              layer        properties                 zooms
    lands.pmtiles        lands        zone, vocation             4–13
    roads.pmtiles        roads        —                          8–13
    paid_zones.pmtiles   paid_zones   name, source, designation  4–13

Inputs: refine_lands, discovery_zones and paid_zones outputs. MapLibre
overzooms past 13, so deeper tiles would only cost size.
"""
from __future__ import annotations

import os
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio
import shapely

from ..region import Region

MAX_ZOOM = 13


def _from_geometry_json(df: pd.DataFrame) -> gpd.GeoDataFrame:
    """Pipeline parquets carry WGS84 lon/lat GeoJSON strings in `geometry_json`."""
    df = df.dropna(subset=["geometry_json"])
    geometry = shapely.from_geojson(df["geometry_json"].tolist())
    return gpd.GeoDataFrame(df.drop(columns="geometry_json"), geometry=geometry, crs="EPSG:4326")


def write_tiles(gdf: gpd.GeoDataFrame, path: Path, layer: str, min_zoom: int) -> None:
    # GDAL refuses to overwrite an existing PMTiles archive.
    path.unlink(missing_ok=True)
    pyogrio.write_dataframe(
        gdf.to_crs("EPSG:3857"),
        path,
        driver="PMTiles",
        layer=layer,
        dataset_options={"MINZOOM": min_zoom, "MAXZOOM": MAX_ZOOM},
    )


def run(region: Region) -> None:
    columns = region.sources["public_lands"].columns
    lands = _from_geometry_json(pd.read_parquet(region.output_dir / "quebec_tde_refined.parquet"))
    lands = lands.rename(
        columns={columns.get("name", "NOM_ZONE"): "zone", columns.get("vocation", "VOCATION"): "vocation"}
    )[["zone", "vocation", "geometry"]]
    roads = _from_geometry_json(
        pd.read_parquet(region.output_dir / "discovery_zones.parquet", columns=["geometry_json"])
    )
    paid = gpd.read_file(region.web_data_dir / "paid_zones.geojson")

    tilesets: list[tuple[str, gpd.GeoDataFrame, int]] = [
        ("lands", lands, 4),
        ("roads", roads, 8),  # the roads layer has minzoom 8 in layers.yaml
        ("paid_zones", paid, 4),
    ]
    for layer, gdf, min_zoom in tilesets:
        path = region.web_data_dir / f"{layer}.pmtiles"
        write_tiles(gdf, path, layer, min_zoom)
        size = os.path.getsize(path) / 1024 / 1024
        print(f"  Wrote {path} ({len(gdf)} features, {size:.1f} MB)")
