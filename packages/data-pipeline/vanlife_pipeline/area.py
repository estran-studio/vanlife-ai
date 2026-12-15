"""Area-scoped data access shared by the steps that work around a point
(`ski_networks`, `candidates`) instead of over a whole region.

Everything here is Québec-shaped for now: file names and the inclusion tenure
model follow `ca-qc`. A region on the exclusion model raises rather than
quietly answering with the wrong tenure logic (D-005).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

import geopandas as gpd
import pandas as pd
import shapely
from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry

from .region import Region, TenureModel


@dataclass(frozen=True)
class Area:
    """A circle around `centre`, plus a wider ring for things that matter
    just outside it (an access road a few km past the search radius)."""
    centre_m: Point              # metric CRS of the region's lands
    window: BaseGeometry         # WGS84
    wide: BaseGeometry           # WGS84, `margin_km` beyond the window


def make_area(
    region: Region, near: tuple[float, float], radius_km: float, margin_km: float = 15.0
) -> Area:
    lat, lon = near
    crs = region.lands_crs
    centre_m = gpd.GeoSeries([Point(lon, lat)], crs=4326).to_crs(crs).iloc[0]
    rings = gpd.GeoSeries(
        [centre_m.buffer(radius_km * 1000), centre_m.buffer((radius_km + margin_km) * 1000)],
        crs=crs,
    ).to_crs(4326)
    return Area(centre_m=centre_m, window=rings.iloc[0], wide=rings.iloc[1])


def parse_near(text: str) -> tuple[float, float]:
    m = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*", text)
    if not m:
        raise ValueError(f"--near expects 'LAT,LON', got {text!r}")
    return float(m.group(1)), float(m.group(2))


def require_inclusion_model(region: Region) -> None:
    if region.land_tenure.model is not TenureModel.INCLUSION:
        raise NotImplementedError(
            f"{region.id} uses the {region.land_tenure.model.value} tenure model; area steps "
            "only implement inclusion (ca-qc). See D-005."
        )


def _lines(df: pd.DataFrame, crs: Any) -> gpd.GeoDataFrame:
    geoms = [shapely.from_geojson(g) for g in df["geometry_json"]]
    return gpd.GeoDataFrame(df.drop(columns=["geometry_json"]), geometry=geoms, crs=4326).to_crs(crs)


def load_mask(region: Region, window: BaseGeometry) -> BaseGeometry:
    """Union of the paid/protected polygons touching `window` (WGS84).

    Grown by the tolerance `paid_zones` simplified them with: the shipped
    polygons can sit up to that far inside the real boundary, and wrongly
    clearing a spot beside a réserve costs more than losing one.
    """
    mask = gpd.read_file(region.web_data_dir / "paid_zones.geojson")
    hit = mask[mask.intersects(window)]
    if hit.empty:
        return hit.union_all()
    tol = float(region.step_config("paid_zones")["simplify_tolerance_m"])
    grown = hit.to_crs(region.lands_crs).buffer(tol).union_all()
    return gpd.GeoSeries([grown], crs=region.lands_crs).to_crs(4326).iloc[0]


def load_public_lands(region: Region, window: BaseGeometry) -> BaseGeometry:
    """Union of the free public-land polygons touching `window` (WGS84).

    Under the inclusion model this is the only thing that grants CROWN tenure.
    """
    require_inclusion_model(region)
    df = pd.read_parquet(
        region.output_dir / "quebec_tde_refined.parquet", columns=["geometry_json"]
    )
    lands = _lines(df, 4326)
    # PATP polygons are not all valid; a union of invalid input throws.
    return lands[lands.intersects(window)].make_valid().union_all()


def load_tracks(region: Region, window: BaseGeometry, mask_wgs: BaseGeometry) -> gpd.GeoDataFrame:
    """Tracks on public land inside `window` (WGS84), minus the paid mask.

    Returned in the region's metric CRS with `osm_id` and `highway`.
    """
    df = pd.read_parquet(
        region.output_dir / "discovery_zones.parquet",
        columns=["osm_id", "highway", "geometry_json"],
        filters=[("highway", "=", "track")],
    )
    tracks = _lines(df, 4326)
    tracks = tracks[tracks.intersects(window)]
    tracks = tracks[~tracks.intersects(mask_wgs)]
    return tracks.to_crs(region.lands_crs)


def load_roads(
    region: Region, window: BaseGeometry, kind: Literal["access", "all"]
) -> BaseGeometry:
    """OSM roads in `window`, unioned, metric CRS.

    `access` = unclassified/tertiary (what you reach a track from); `all`
    adds forestry tracks (anything you could plausibly drive up to).
    """
    df = pd.read_parquet(
        region.output_dir / "quebec_roads_osm.parquet",
        columns=["highway", "geometry_json"],
        filters=[("highway", "!=", "track")] if kind == "access" else None,
    )
    roads = _lines(df, 4326)
    roads = roads[roads.intersects(window)]
    return roads.to_crs(region.lands_crs).union_all()


def load_aq_roads(region: Region, window: BaseGeometry) -> gpd.GeoDataFrame:
    """AQréseau segments touching `window` (WGS84), as lines in the metric CRS,
    with who manages them (`Gestion`) and their class — the winter-access input.
    """
    path = region.output_dir / "quebec_roads.parquet"
    if not path.exists():
        raise FileNotFoundError(f"{path} missing — run the download step (AQréseau, `roads` source)")
    df = pd.read_parquet(path, columns=["NomRte", "NoRte", "ClsRte", "CaractRte", "Gestion", "geom"])
    geoms = shapely.from_wkb(df["geom"].to_numpy())
    window_m = gpd.GeoSeries([window], crs=4326).to_crs(region.roads_crs).iloc[0]
    keep = shapely.intersects(geoms, window_m)
    roads = gpd.GeoDataFrame(
        df.loc[keep].drop(columns=["geom"]), geometry=geoms[keep], crs=region.roads_crs
    ).to_crs(region.lands_crs)
    roads = roads.explode(index_parts=False).reset_index(drop=True)
    return roads[roads.geometry.geom_type == "LineString"].reset_index(drop=True)
