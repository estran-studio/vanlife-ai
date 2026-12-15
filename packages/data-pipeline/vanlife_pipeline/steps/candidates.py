"""Step: level-0 sleep candidates around a point (D-003), from OSM tags alone.

Three physical signatures, each a place that is already graded, bare, and
reachable — no imagery needed:

  quarry          landuse=quarry polygons (gravel pits)           Signal.QUARRY
  abandoned rail  railway=abandoned|disused, where a road meets it  Signal.ABANDONED_RAIL
  track entry     where a forestry-track network meets a road     Signal.TRACK

Area-scoped (`--near LAT,LON --radius-km N`), written to
`<output>/<name>.candidates.jsonl`, one `spots.Candidate` per line.

What it will not do, on purpose:
  - Treat a candidate as legal to sleep on. Tenure is a score input; the only
    absolute bar is the paid/protected mask, enforced here and re-checked by
    `invariants.assert_clean` (VL-3/4/5/6) before anything is written.
  - Emit highway=rest_area: overnight rules at haltes routières are not
    verified, and a wrong "you may sleep here" costs more than a missed spot.
  - Cover regions on the exclusion tenure model (ca-nl): `area.py` refuses.
"""
from __future__ import annotations

import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import geopandas as gpd
from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry
from shapely.ops import nearest_points

from ..area import (
    load_mask,
    load_public_lands,
    load_roads,
    load_tracks,
    make_area,
    require_inclusion_model,
)
from ..discretion import Buildings
from ..geometry import cluster_networks, entry_point
from ..invariants import assert_clean
from ..osm import pbf_path, read_abandoned_rail, read_quarries
from ..region import Region
from ..spots import Candidate, Signal, Tenure
from ..winter import RoadNet
from .access import access_path, buildings_path, load_access, load_buildings

# Access values that make a polygon/way a no-go however well it matches.
CLOSED_ACCESS = frozenset({"private", "no"})

_HSTORE = re.compile(r'"((?:[^"\\]|\\.)*)"=>"((?:[^"\\]|\\.)*)"')


def parse_other_tags(raw: str | None) -> dict[str, str]:
    """GDAL's OSM driver puts unmapped tags in one hstore string:
    `"access"=>"private","operator"=>"X"`."""
    if not raw:
        return {}
    return {k: v for k, v in _HSTORE.findall(raw)}


def _osm_id(value: Any) -> int | None:
    """Ids arrive as int, float, None or NaN depending on column nulls."""
    if value is None or value != value:  # NaN
        return None
    return int(value)


def is_closed(tags: dict[str, str]) -> bool:
    return tags.get("access", "").lower() in CLOSED_ACCESS


@dataclass(frozen=True)
class Raw:
    """A candidate before tenure, mask and invariants. `point` is metric."""
    id: str
    point: Point
    signal: Signal
    props: dict[str, Any] = field(default_factory=dict)
    gap_m: float | None = None  # road distance when the producer already knows it


# --- Producers (pure: metric GeoDataFrames in, Raw out) ----------------------

def quarry_raws(quarries_m: gpd.GeoDataFrame, min_area_m2: float = 500.0) -> list[Raw]:
    out = []
    for _, row in quarries_m.iterrows():
        tags = parse_other_tags(row.get("other_tags"))
        geom = row.geometry
        if geom is None or geom.is_empty or is_closed(tags) or geom.area < min_area_m2:
            continue
        rel, way = _osm_id(row.get("osm_id")), _osm_id(row.get("osm_way_id"))
        if rel is None and way is None:
            continue
        ident = f"quarry-r{rel}" if rel is not None else f"quarry-w{way}"
        props = {"name": row.get("name") or "", "area_m2": round(geom.area)}
        for key in ("resource", "operator", "disused"):
            if key in tags:
                props[key] = tags[key]
        out.append(Raw(ident, geom.representative_point(), Signal.QUARRY, props))
    return out


def rail_raws(
    rail_m: gpd.GeoDataFrame, roads_m: BaseGeometry, max_gap_m: float
) -> list[Raw]:
    """For each abandoned way, the point of the grade nearest a road — where
    you can actually drive onto it."""
    out = []
    for _, row in rail_m.iterrows():
        tags = parse_other_tags(row.get("other_tags"))
        if row.geometry is None or row.geometry.is_empty or is_closed(tags):
            continue
        on_rail, on_road = nearest_points(row.geometry, roads_m)
        gap = float(on_rail.distance(on_road))
        if gap <= max_gap_m:
            props = {"name": row.get("name") or "", "railway": row.get("railway") or ""}
            out.append(Raw(f"rail-{int(row['osm_id'])}", on_rail, Signal.ABANDONED_RAIL, props, gap))
    return out


def track_entry_raws(
    tracks_m: gpd.GeoDataFrame, access_m: BaseGeometry, max_gap_m: float, min_km: float = 0.3
) -> list[Raw]:
    out = []
    for _, network in cluster_networks(tracks_m, min_km=min_km):
        entry, gap = entry_point(network, access_m)
        if gap > max_gap_m:
            continue
        nearest = tracks_m.distance(entry).idxmin()
        out.append(
            Raw(
                f"track-{int(tracks_m.loc[nearest, 'osm_id'])}",
                entry,
                Signal.TRACK,
                {"network_km": round(network.length / 1000, 1)},
                gap,
            )
        )
    return out


# --- Assembly ----------------------------------------------------------------

def finalize(
    raws: Sequence[Raw],
    *,
    region: Region,
    crs: Any,
    roads_m: BaseGeometry,
    public_wgs: BaseGeometry,
    mask_wgs: BaseGeometry,
    max_road_m: float,
    min_sep_m: float,
) -> list[Candidate]:
    """Road distance, mask, tenure, de-duplication — then the invariants."""
    pts_wgs = gpd.GeoSeries([r.point for r in raws], crs=crs).to_crs(4326)
    kept: list[tuple[Raw, Point, float]] = []
    for raw, wgs in zip(raws, pts_wgs, strict=True):
        gap = raw.gap_m if raw.gap_m is not None else float(roads_m.distance(raw.point))
        if gap > max_road_m or mask_wgs.covers(wgs):
            continue
        kept.append((raw, wgs, gap))

    # Strongest evidence first, so a track entry beside a pit yields to the pit.
    kept.sort(key=lambda t: (-Signal.rank(t[0].signal), t[2], t[0].id))
    chosen: list[tuple[Raw, Point, float]] = []
    for item in kept:
        if all(item[0].point.distance(c[0].point) >= min_sep_m for c in chosen):
            chosen.append(item)

    cands = [
        Candidate(
            id=raw.id,
            lon=wgs.x,
            lat=wgs.y,
            signal=raw.signal,
            tenure=Tenure.CROWN if public_wgs.covers(wgs) else region.land_tenure.default,
            road_distance_m=round(gap, 1),
            region_id=region.id,
            props=raw.props,
        )
        for raw, wgs, gap in chosen
    ]
    assert_clean(
        cands,
        bbox=region.bbox,
        exclusion=mask_wgs,
        max_road_distance_m=max_road_m,
        min_separation_m=min_sep_m * 0.99,  # metric vs great-circle rounding
    )
    return cands


def annotate(
    cands: Sequence[Candidate], *, crs: Any, net: RoadNet, buildings: Buildings
) -> list[Candidate]:
    """Add discretion (from nearby buildings) and winter access (from the
    nearest road) to each candidate. Neither is a filter: both are score inputs.
    """
    if not cands:
        return []
    pts = gpd.GeoSeries([Point(c.lon, c.lat) for c in cands], crs=4326).to_crs(crs)
    out = []
    for c, p in zip(cands, pts, strict=True):
        exposure = buildings.exposure(p.x, p.y)
        road = net.locate(p)
        props = {
            **c.props,
            "nearest_building_m": round(exposure.nearest_m),
            "buildings_500m": exposure.within_500m,
        }
        winter = walk_in = None
        if road is not None:
            props.update(road_name=road.road_name, road_gestion=road.gestion)
            winter = road.winter
            walk_in = None if math.isinf(road.walk_in_m) else round(road.walk_in_m)
        out.append(
            replace(c, discretion=round(exposure.score, 3), winter=winter, walk_in_m=walk_in, props=props)
        )
    return out


# --- Persistence ---------------------------------------------------------------

def save_candidates(cands: Sequence[Candidate], path: Path) -> None:
    path.write_text("".join(json.dumps(c.to_record(), ensure_ascii=False) + "\n" for c in cands))


def load_candidates(path: Path) -> list[Candidate]:
    return [Candidate.from_record(json.loads(line)) for line in path.read_text().splitlines() if line]


def candidates_path(region: Region, name: str) -> Path:
    return region.output_dir / f"{name}.candidates.jsonl"


def run(
    region: Region,
    near: tuple[float, float],
    radius_km: float = 40.0,
    name: str = "area",
    max_road_m: float = 300.0,
    min_sep_m: float = 150.0,
    min_quarry_m2: float = 500.0,
) -> Path:
    require_inclusion_model(region)
    area = make_area(region, near, radius_km)
    crs = region.lands_crs
    bbox = tuple(float(v) for v in area.window.bounds)
    assert len(bbox) == 4

    pbf = pbf_path(region)

    mask = load_mask(region, area.wide)
    public = load_public_lands(region, area.wide)
    roads_all = load_roads(region, area.wide, "all")
    access = load_roads(region, area.wide, "access")

    print("  reading quarries from the OSM extract (about a minute) ...")
    quarries = read_quarries(pbf, bbox).to_crs(crs)
    print("  reading abandoned railways ...")
    rail = read_abandoned_rail(pbf, bbox).to_crs(crs)
    tracks = load_tracks(region, area.window, mask)
    print(f"  {len(quarries)} quarries, {len(rail)} abandoned-rail ways, {len(tracks)} track segments")

    raws = [
        *quarry_raws(quarries, min_quarry_m2),
        *rail_raws(rail, roads_all, max_road_m),
        *track_entry_raws(tracks, access, max_road_m),
    ]
    cands = finalize(
        raws,
        region=region,
        crs=crs,
        roads_m=roads_all,
        public_wgs=public,
        mask_wgs=mask,
        max_road_m=max_road_m,
        min_sep_m=min_sep_m,
    )
    all_buildings, _ = load_buildings(buildings_path(region, name))
    cands = annotate(cands, crs=crs, net=load_access(access_path(region, name)), buildings=all_buildings)
    by_signal: dict[str, int] = {}
    for c in cands:
        by_signal[c.signal.value] = by_signal.get(c.signal.value, 0) + 1
    by_tenure: dict[str, int] = {}
    for c in cands:
        by_tenure[c.tenure.value] = by_tenure.get(c.tenure.value, 0) + 1
    print(f"  {len(raws)} raw → {len(cands)} candidates  {by_signal}  tenure {by_tenure}")
    winter: dict[str, int] = {}
    for c in cands:
        key = c.winter.value if c.winter else "unknown"
        winter[key] = winter.get(key, 0) + 1
    quiet = sum(1 for c in cands if (c.discretion or 0) >= 0.7)
    print(f"  winter access {winter}; {quiet} quiet (discretion ≥ 0.7)")

    out = candidates_path(region, name)
    save_candidates(cands, out)
    print(f"  wrote {out}")
    return out
