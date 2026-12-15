"""Step: cross-country-ski networks around a point, as a GPX.

A network is a cluster of connected OSM `track` ways on public land, outside
the paid/protected mask (`paid_zones.geojson`), long enough to ski a day on.
For each one we report the road-access gap (how far the nearest road is from
the network), elevation range, and the snow depth modelled *now* at the
entry and at the high point — so the same command can be re-run the morning
after a storm to see where the snow actually is.

Area-scoped, not region-wide: run it with `--near LAT,LON --radius-km N`.
Not part of `all`.

Networks are candidates, not groomed trails. Nothing here says a track is
skiable, only that it is public, mapped, and not inside a known bar.
"""
from __future__ import annotations

import json
import math
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import geopandas as gpd
import gpxpy
import gpxpy.gpx
import requests
import shapely.geometry
from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry

from ..area import load_mask, load_roads, load_tracks, make_area
from ..geometry import cluster_networks, entry_point
from ..region import Region
from ..spots import Attractor
from ..winter import RoadAccess, RoadNet
from .access import access_path, load_access

ELEVATION_URL = "https://api.open-meteo.com/v1/elevation"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# Fetchers take WGS84 points and return one value per point (None = no data).
Fetcher = Callable[[Sequence[Point]], list[float | None]]


@dataclass(frozen=True)
class Network:
    cid: int
    km: float
    gap_m: float          # entry point to the nearest access road
    dist_km: float        # network to the search centre
    entry: Point          # WGS84, on the network, closest to a road
    high: Point | None    # WGS84, highest sampled point
    z_min: float | None
    z_max: float | None
    snow_entry_cm: float | None
    snow_high_cm: float | None
    geometry: BaseGeometry  # WGS84


def sample_points(network_m: BaseGeometry, max_points: int = 60) -> list[Point]:
    lines = list(getattr(network_m, "geoms", [network_m]))
    pts = [ln.interpolate(f, normalized=True) for ln in lines for f in (0, 0.25, 0.5, 0.75, 1)]
    return pts[:max_points]


def _to_wgs(geoms: Sequence[BaseGeometry], crs: Any) -> list[BaseGeometry]:
    return list(gpd.GeoSeries(list(geoms), crs=crs).to_crs(4326))


def build_networks(
    tracks_m: gpd.GeoDataFrame,
    access_m: BaseGeometry,
    centre_m: Point,
    elevations: Fetcher,
    snow_depth_m: Fetcher,
    min_km: float = 3.0,
) -> list[Network]:
    clusters = cluster_networks(tracks_m, min_km=min_km)
    if not clusters:
        return []
    crs = tracks_m.crs
    entries = [entry_point(g, access_m) for _, g in clusters]
    samples = [sample_points(g) for _, g in clusters]
    samples_wgs = [_to_wgs(s, crs) for s in samples]

    flat = [p for s in samples_wgs for p in s]
    z_flat = elevations(flat)
    entries_wgs = _to_wgs([e for e, _ in entries], crs)

    highs: list[Point | None] = []
    z_ranges: list[tuple[float | None, float | None]] = []
    pos = 0
    for s in samples_wgs:
        z = z_flat[pos : pos + len(s)]
        pos += len(s)
        known = [(v, p) for v, p in zip(z, s, strict=True) if v is not None]
        if known:
            zmax, high = max(known, key=lambda t: t[0])
            z_ranges.append((min(v for v, _ in known), zmax))
            highs.append(high)
        else:
            z_ranges.append((None, None))
            highs.append(None)

    query = list(entries_wgs) + [h for h in highs if h is not None]
    snow = snow_depth_m(query)
    snow_entry = snow[: len(clusters)]
    it = iter(snow[len(clusters) :])
    snow_high = [next(it) if h is not None else None for h in highs]

    def cm(v: float | None) -> float | None:
        return None if v is None else round(v * 100)

    networks = []
    for k, (cid, geom) in enumerate(clusters):
        networks.append(
            Network(
                cid=cid,
                km=geom.length / 1000,
                gap_m=entries[k][1],
                dist_km=geom.distance(centre_m) / 1000,
                entry=entries_wgs[k],
                high=highs[k],
                z_min=z_ranges[k][0],
                z_max=z_ranges[k][1],
                snow_entry_cm=cm(snow_entry[k]),
                snow_high_cm=cm(snow_high[k]),
                geometry=_to_wgs([geom], crs)[0],
            )
        )
    return networks


def to_gpx(networks: Sequence[Network]) -> str:
    gpx = gpxpy.gpx.GPX()
    for n in networks:
        gpx.waypoints.append(
            gpxpy.gpx.GPXWaypoint(
                n.entry.y, n.entry.x, name=f"#{n.cid} départ {n.km:.0f} km",
                comment=_summary(n),
            )
        )
        if n.high is not None and n.z_max is not None:
            gpx.waypoints.append(
                gpxpy.gpx.GPXWaypoint(n.high.y, n.high.x, name=f"#{n.cid} haut {n.z_max:.0f} m")
            )
        track = gpxpy.gpx.GPXTrack(name=f"Réseau #{n.cid} ({n.km:.0f} km)")
        gpx.tracks.append(track)
        for line in getattr(n.geometry, "geoms", [n.geometry]):
            track.segments.append(
                gpxpy.gpx.GPXTrackSegment(
                    [gpxpy.gpx.GPXTrackPoint(y, x) for x, y in line.coords]
                )
            )
    return str(gpx.to_xml())


# Snow depth (cm) at which a network counts as fully skiable, and the length
# (km) at which it counts as a full day out. Both saturate: more is not "more
# attractive", it is just enough.
FULL_SNOW_CM = 30.0
FULL_DAY_KM = 15.0


def attractor_weight(n: Network) -> float:
    """How much a network should pull sleep spots toward it, in [0,1].

    Snow is the gate: with none (or no data) the weight is 0 and the network
    stops attracting. We never claim snow we have not modelled.
    """
    depths = [d for d in (n.snow_entry_cm, n.snow_high_cm) if d is not None]
    if not depths:
        return 0.0
    snow = min(sum(depths) / len(depths) / FULL_SNOW_CM, 1.0)
    return snow * min(n.km / FULL_DAY_KM, 1.0)


def winter_access_of(
    networks: Sequence[Network], net: RoadNet, crs: Any
) -> dict[int, RoadAccess | None]:
    """Winter reach of the road each network is entered from."""
    if not networks:
        return {}
    pts = gpd.GeoSeries([n.entry for n in networks], crs=4326).to_crs(crs)
    return {n.cid: net.locate(p) for n, p in zip(networks, pts, strict=True)}


def to_attractors(
    networks: Sequence[Network], winter: Mapping[int, RoadAccess | None] | None = None
) -> list[Attractor]:
    """One `ski` attractor per network, at the place you start skiing."""
    out = []
    for n in networks:
        props: dict[str, Any] = {
            "km": round(n.km, 1),
            "snow_entry_cm": n.snow_entry_cm,
            "snow_high_cm": n.snow_high_cm,
            "gap_m": round(n.gap_m),
        }
        road = (winter or {}).get(n.cid)
        if road is not None:
            props.update(
                winter=road.winter.value,
                walk_in_m=None if math.isinf(road.walk_in_m) else round(road.walk_in_m),
                road_name=road.road_name,
                road_gestion=road.gestion,
            )
        out.append(
            Attractor(
                id=f"ski-{n.cid}",
                lon=n.entry.x,
                lat=n.entry.y,
                kind="ski",
                weight=round(attractor_weight(n), 3),
                props=props,
            )
        )
    return out


def to_geojson(networks: Sequence[Network]) -> dict[str, Any]:
    """The networks' tracks as a GeoJSON FeatureCollection (WGS84)."""
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": shapely.geometry.mapping(n.geometry),
                "properties": {"id": f"ski-{n.cid}", "km": round(n.km, 1)},
            }
            for n in networks
        ],
    }


def networks_path(region: Region, name: str) -> Path:
    return region.output_dir / f"{name}.networks.geojson"


def attractors_path(region: Region, name: str) -> Path:
    return region.output_dir / f"{name}.attractors.jsonl"


def _summary(n: Network) -> str:
    snow = "?" if n.snow_entry_cm is None else f"{n.snow_entry_cm:.0f} cm"
    high = "?" if n.snow_high_cm is None else f"{n.snow_high_cm:.0f} cm"
    return (
        f"{n.km:.0f} km, route à {n.gap_m:.0f} m, "
        f"{n.dist_km:.0f} km du centre; neige modélisée: départ {snow}, haut {high}"
    )


# --- Network I/O: Open-Meteo, batched with backoff --------------------------

def _batched(
    points: Sequence[Point],
    url: str,
    per_call: int,
    params: dict[str, Any],
    pick: Callable[[Any], list[float | None]],
) -> list[float | None]:
    out: list[float | None] = []
    for s in range(0, len(points), per_call):
        chunk = points[s : s + per_call]
        q = dict(
            params,
            latitude=",".join(f"{p.y:.5f}" for p in chunk),
            longitude=",".join(f"{p.x:.5f}" for p in chunk),
        )
        for _attempt in range(8):
            r = requests.get(url, params=q, timeout=30)
            j = r.json()
            if r.status_code == 200 and not (isinstance(j, dict) and j.get("error")):
                out += pick(j)
                break
            time.sleep(20)
        else:
            raise RuntimeError(f"{url}: still failing after 8 attempts: {str(j)[:200]}")
        time.sleep(2)  # public API, stay polite
    return out


def fetch_elevations(points: Sequence[Point]) -> list[float | None]:
    return _batched(points, ELEVATION_URL, 100, {}, lambda j: list(j["elevation"]))


def fetch_snow_depth_m(points: Sequence[Point]) -> list[float | None]:
    def pick(j: Any) -> list[float | None]:
        items = j if isinstance(j, list) else [j]
        return [x["current"]["snow_depth"] for x in items]

    return _batched(
        points, FORECAST_URL, 50, {"current": "snow_depth", "timezone": "auto"}, pick
    )


def run(
    region: Region,
    near: tuple[float, float],
    radius_km: float = 40.0,
    name: str = "ski",
    min_km: float = 3.0,
    out_dir: Path | None = None,
) -> Path:
    area = make_area(region, near, radius_km)
    centre_m = area.centre_m

    mask = load_mask(region, area.wide)
    tracks = load_tracks(region, area.window, mask)
    print(f"  {len(tracks)} track segments on public land, outside the mask")
    access = load_roads(region, area.wide, "access")
    networks = build_networks(
        tracks, access, centre_m, fetch_elevations, fetch_snow_depth_m, min_km=min_km
    )
    print(f"  {len(networks)} networks ≥ {min_km:g} km")
    for n in sorted(networks, key=lambda n: n.dist_km):
        print(f"    #{n.cid:<3} {_summary(n)}")

    out = (out_dir or region.output_dir) / f"{name}.gpx"
    out.write_text(to_gpx(networks))
    winter = winter_access_of(networks, load_access(access_path(region, name)), region.lands_crs)
    for n in sorted(networks, key=lambda n: n.dist_km):
        road = winter[n.cid]
        if road is not None:
            walk = "?" if math.isinf(road.walk_in_m) else f"{road.walk_in_m / 1000:.1f} km"
            print(f"    #{n.cid:<3} entrée sur {road.road_name or '?'} ({road.gestion}) — accès hiver {road.winter.value}, marche {walk}")
    attractors = to_attractors(networks, winter)
    attractors_path(region, name).write_text(
        "".join(json.dumps(a.to_record()) + "\n" for a in attractors)
    )
    networks_path(region, name).write_text(json.dumps(to_geojson(networks)))
    print(f"  wrote {out} + {attractors_path(region, name).name}, {networks_path(region, name).name}")
    return out


__all__ = ["Network", "build_networks", "run", "to_attractors", "to_gpx"]
