"""Step: winter access and discretion context around a point.

Reads AQréseau (who manages each road) and the OSM building footprints, then
writes the two files the other area steps consume:

    <name>.access.parquet     road segments with their winter class (metric WKB)
    <name>.buildings.parquet  building positions (metric x, y)

`candidates` uses them to rate each spot's discretion and winter reach,
`ski_networks` to say whether a ski start can be reached by van, `plan` to draw
the roads. Slow (the building layer is a full OSM scan, a few minutes) and
independent of the weather: run it once per area, not after every storm.

Classes are estimates (see `winter.py`): nothing here says a road *is* plowed.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

import geopandas as gpd
import numpy as np
import numpy.typing as npt
import pandas as pd
import shapely

from ..area import load_aq_roads, make_area, require_inclusion_model
from ..discretion import Buildings
from ..osm import pbf_path, read_buildings
from ..region import Region
from ..spots import WinterAccess
from ..winter import NOT_DRIVABLE, YEAR_ROUND_BUILDINGS, RoadNet, classify_segment


def access_path(region: Region, name: str) -> Path:
    return region.output_dir / f"{name}.access.parquet"


def buildings_path(region: Region, name: str) -> Path:
    return region.output_dir / f"{name}.buildings.parquet"


def build_road_net(roads: gpd.GeoDataFrame, year_round: Buildings) -> RoadNet:
    """Classify every drivable AQréseau segment and assemble the network.

    Ferries and pedestrian streets are dropped first: they are not roads a van
    uses, and left in they would let the network "walk" across the river.
    """
    roads = roads[~roads["ClsRte"].isin(NOT_DRIVABLE)].reset_index(drop=True)
    access = [
        classify_segment(g, c, k)
        for g, c, k in zip(roads["Gestion"], roads["ClsRte"], roads["CaractRte"], strict=True)
    ]
    # Only municipal local roads depend on who lives along them; skip the
    # building lookup for everything else.
    dwelling = [
        g == "Municipal" and c == "Locale" and year_round.near_line(line)
        for g, c, line in zip(roads["Gestion"], roads["ClsRte"], roads.geometry, strict=True)
    ]
    names = [
        n or (f"Route {r}" if r else "")
        for n, r in zip(roads["NomRte"], roads["NoRte"], strict=True)
    ]
    return RoadNet(
        list(roads.geometry),
        access,
        [g or "" for g in roads["Gestion"]],
        [c or "" for c in roads["ClsRte"]],
        names,
        dwelling_edges=dwelling,
    )


def save_access(net: RoadNet, path: Path) -> None:
    pd.DataFrame(
        {
            "geom": [ln.wkb for ln in net.lines],
            "winter": [a.value for a in net.access],
            "gestion": net.gestion,
            "road_class": net.road_class,
            "name": net.names,
        }
    ).to_parquet(path)


def load_access(path: Path) -> RoadNet:
    if not path.exists():
        raise FileNotFoundError(f"{path} missing — run `access` for this area first")
    df = pd.read_parquet(path)
    return RoadNet(
        list(shapely.from_wkb(df["geom"].to_numpy())),
        [WinterAccess(w) for w in df["winter"]],
        list(df["gestion"]),
        list(df["road_class"]),
        list(df["name"]),
    )


def save_buildings(xy: npt.NDArray[np.float64], kinds: list[str], path: Path) -> None:
    pd.DataFrame({"x": xy[:, 0], "y": xy[:, 1], "building": kinds}).to_parquet(path)


def load_buildings(path: Path) -> tuple[Buildings, Buildings]:
    """(all buildings, year-round dwellings) from the saved file."""
    if not path.exists():
        raise FileNotFoundError(f"{path} missing — run `access` for this area first")
    df = pd.read_parquet(path)
    xy = df[["x", "y"]].to_numpy(dtype=np.float64)
    home = df["building"].isin(YEAR_ROUND_BUILDINGS).to_numpy()
    return Buildings(xy), Buildings(xy[home])


def run(
    region: Region, near: tuple[float, float], radius_km: float = 40.0, name: str = "area"
) -> Path:
    require_inclusion_model(region)
    area = make_area(region, near, radius_km)
    bbox = tuple(float(v) for v in area.wide.bounds)
    assert len(bbox) == 4

    print("  reading AQréseau roads ...")
    roads = load_aq_roads(region, area.wide)
    print(f"  {len(roads)} road segments")

    print("  reading buildings from the OSM extract (a few minutes) ...")
    raw = read_buildings(pbf_path(region), bbox).to_crs(region.lands_crs)
    centroids = raw.geometry.centroid
    xy = np.column_stack([centroids.x.to_numpy(), centroids.y.to_numpy()])
    kinds = [str(b) for b in raw["building"]]
    homes = np.array([k in YEAR_ROUND_BUILDINGS for k in kinds])
    print(f"  {len(kinds)} buildings, {int(homes.sum())} that could be year-round homes")

    net = build_road_net(roads, Buildings(xy[homes]))
    by_class = Counter(a.value for a in net.access)
    reach_km = float(net.length[net.reach].sum()) / 1000
    print(f"  winter classes {dict(by_class)}; plowed reach {reach_km:.0f} km")

    out = access_path(region, name)
    save_access(net, out)
    save_buildings(xy, kinds, buildings_path(region, name))
    print(f"  wrote {out.name} + {buildings_path(region, name).name}")
    return out
