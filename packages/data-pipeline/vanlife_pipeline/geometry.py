"""Small metric-space geometry helpers shared by the area steps."""
from __future__ import annotations

import geopandas as gpd
from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points


def cluster_networks(
    tracks_m: gpd.GeoDataFrame, join_m: float = 40.0, min_km: float = 3.0
) -> list[tuple[int, BaseGeometry]]:
    """Group track segments whose `join_m` buffers touch; keep clusters of at
    least `min_km` of track. Ids are stable for a given input (largest first)."""
    if tracks_m.empty:
        return []
    union = tracks_m.buffer(join_m).union_all()
    blobs = gpd.GeoDataFrame(geometry=list(getattr(union, "geoms", [union])), crs=tracks_m.crs)
    joined = gpd.sjoin(tracks_m[["geometry"]], blobs, predicate="intersects")
    blob_of = joined.groupby(level=0)["index_right"].first()
    out = []
    for idx in blob_of.groupby(blob_of).groups.values():
        geom = tracks_m.loc[idx].geometry.union_all()
        if geom.length / 1000 >= min_km:
            out.append((geom.length, geom))
    out.sort(key=lambda t: -t[0])
    return [(i + 1, g) for i, (_, g) in enumerate(out)]


def entry_point(network_m: BaseGeometry, access_m: BaseGeometry) -> tuple[Point, float]:
    """Point of the network closest to any access road, and that distance."""
    on_network, on_road = nearest_points(network_m, access_m)
    return on_network, float(on_network.distance(on_road))
