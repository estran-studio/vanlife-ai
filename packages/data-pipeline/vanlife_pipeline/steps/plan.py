"""Step: "sleep here, ski there" — score an area's sleep candidates against its
ski networks and write one GPX of ranked waypoints.

Reads what the two area steps wrote (same `--name`):

    <name>.candidates.jsonl    from `candidates`
    <name>.attractors.jsonl    from `ski_networks` (weight 0 where there is no snow)

Writes `<name>.plan.gpx`. Cheap and offline: rerun it after each
`ski_networks` refresh to see the ranking move with the snow.

A rank is a recommendation about *where it is worth trying*, never a claim
that sleeping there is allowed. Every waypoint says what we know about tenure,
and says so loudly when we do not know.
"""
from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import geopandas as gpd
import gpxpy
import gpxpy.gpx
import numpy as np
import shapely
import shapely.geometry
from shapely.geometry import Point

from ..invariants import assert_clean, haversine_m
from ..region import Region
from ..scoring import ScoreWeights, score_candidates
from ..spots import Attractor, Candidate, Signal, Tenure, WinterAccess
from ..winter import RoadNet
from .access import access_path, load_access
from .candidates import candidates_path, load_candidates
from .ski_networks import attractors_path, networks_path

SIGNAL_FR = {
    Signal.QUARRY: "Carrière / gravière",
    Signal.ABANDONED_RAIL: "Ancienne voie ferrée",
    Signal.TRACK: "Entrée de chemin forestier",
    Signal.BROWNFIELD: "Terrain dégagé",
    Signal.REST_AREA: "Halte",
    Signal.LANDCOVER_BARE: "Sol nu (image)",
    Signal.KNOWN_SPOT: "Spot connu",
}
TENURE_FR = {
    Tenure.CROWN: "terre publique",
    Tenure.UNKNOWN: "tenure INCONNUE — vérifier avant de s'installer",
    Tenure.PRIVATE_TITLE: "titre privé probable",
}


@dataclass(frozen=True)
class Pick:
    rank: int
    candidate: Candidate
    ski: Attractor | None   # nearest attractor that actually has snow
    ski_km: float | None


def load_attractors(path: Path) -> list[Attractor]:
    return [Attractor.from_record(json.loads(line)) for line in path.read_text().splitlines() if line]


def plan(
    candidates: Sequence[Candidate],
    attractors: Sequence[Attractor],
    weights: ScoreWeights = ScoreWeights(),
    top: int = 25,
) -> list[Pick]:
    scored = score_candidates(candidates, attractors, weights)
    assert_clean(scored)
    live = [a for a in attractors if a.weight > 0]
    picks = []
    for i, c in enumerate(scored[:top], start=1):
        nearest = min(
            live, key=lambda a: haversine_m(c.lon, c.lat, a.lon, a.lat), default=None
        )
        km = None if nearest is None else haversine_m(c.lon, c.lat, nearest.lon, nearest.lat) / 1000
        picks.append(Pick(i, c, nearest, km))
    return picks


WINTER_FR = {
    WinterAccess.PLOWED: "route déneigée (réseau provincial)",
    WinterAccess.LIKELY: "déneigement probable",
    WinterAccess.UNCERTAIN: "déneigement INCERTAIN",
    WinterAccess.UNLIKELY: "déneigement improbable",
}


def weights_for(attractors: Sequence[Attractor]) -> ScoreWeights:
    """Winter reach matters only when there is snow to ski on."""
    snowy = any(a.weight > 0 for a in attractors)
    return ScoreWeights(winter=0.3) if snowy else ScoreWeights()


def _describe(p: Pick) -> str:
    c = p.candidate
    parts = [
        f"{SIGNAL_FR[c.signal]} · {TENURE_FR[c.tenure]}",
        f"route à {c.road_distance_m:.0f} m" if c.road_distance_m is not None else "route ?",
    ]
    if c.props.get("area_m2"):
        parts.append(f"{c.props['area_m2']} m²")
    if c.winter is not None:
        walk = "" if c.walk_in_m is None else f", marche {c.walk_in_m / 1000:.1f} km"
        parts.append(f"hiver : {WINTER_FR[c.winter]}{walk}")
    if c.discretion is not None:
        near = c.props.get("nearest_building_m")
        parts.append(
            f"discrétion {c.discretion:.2f}" + (f" (maison à {near} m)" if near is not None else "")
        )
    if p.ski is not None and p.ski_km is not None:
        snow = p.ski.props.get("snow_entry_cm")
        parts.append(
            f"ski: {p.ski.props.get('km', '?')} km à {p.ski_km:.0f} km, "
            f"neige modélisée {'?' if snow is None else f'{snow:.0f} cm'}"
        )
    else:
        parts.append("aucun réseau de ski avec neige modélisée")
    return " · ".join(parts)


def to_gpx(picks: Sequence[Pick], attractors: Sequence[Attractor]) -> str:
    gpx = gpxpy.gpx.GPX()
    for p in picks:
        c = p.candidate
        name = c.props.get("name") or SIGNAL_FR[c.signal]
        gpx.waypoints.append(
            gpxpy.gpx.GPXWaypoint(
                c.lat, c.lon,
                name=f"{p.rank:02d} {name} ({c.score:.2f})",
                comment=_describe(p),
                symbol="Campground",
            )
        )
    for a in attractors:
        if a.weight > 0:
            snow = a.props.get("snow_entry_cm")
            gpx.waypoints.append(
                gpxpy.gpx.GPXWaypoint(
                    a.lat, a.lon,
                    name=f"Ski {a.id} ({a.props.get('km', '?')} km)",
                    comment=f"neige modélisée {'?' if snow is None else f'{snow:.0f} cm'} au départ",
                    symbol="Skiing Area",
                )
            )
    return str(gpx.to_xml())


def to_web_geojson(
    picks: Sequence[Pick], attractors: Sequence[Attractor], networks: dict[str, object]
) -> dict[str, object]:
    """What the site draws: ranked sleep spots, ski starts, ski tracks.

    Structured properties, not prose — the site formats them in the user's
    language. Only networks with snow are starts; every network keeps its track.
    """
    def pt(lon: float, lat: float) -> dict[str, object]:
        return {"type": "Point", "coordinates": [round(lon, 5), round(lat, 5)]}

    features: list[dict[str, object]] = []
    for p in picks:
        c = p.candidate
        props: dict[str, object] = {
            "kind": "sleep", "rank": p.rank, "id": c.id, "signal": c.signal.value,
            "tenure": c.tenure.value, "score": round(c.score or 0.0, 3),
            "road_distance_m": c.road_distance_m, "discretion": c.discretion,
            "winter": c.winter.value if c.winter else None, "walk_in_m": c.walk_in_m,
        }
        for key in ("name", "area_m2", "network_km", "railway", "resource", "road_name"):
            if c.props.get(key):
                props[key] = c.props[key]
        for key in ("nearest_building_m", "buildings_500m"):  # 0 is information here
            if key in c.props:
                props[key] = c.props[key]
        if p.ski is not None and p.ski_km is not None:
            props.update(
                ski_id=p.ski.id, ski_km_away=round(p.ski_km, 1),
                ski_network_km=p.ski.props.get("km"), ski_snow_cm=p.ski.props.get("snow_entry_cm"),
            )
        features.append({"type": "Feature", "geometry": pt(c.lon, c.lat), "properties": props})
    for a in attractors:
        if a.weight > 0:
            features.append({
                "type": "Feature", "geometry": pt(a.lon, a.lat),
                "properties": {"kind": "ski_start", "id": a.id, "weight": a.weight, **a.props},
            })
    for f in networks["features"]:  # type: ignore[attr-defined]
        features.append({**f, "properties": {"kind": "ski_network", **f["properties"]}})
    return {"type": "FeatureCollection", "features": features}


def write_web(
    region: Region, name: str, collection: dict[str, object], access: dict[str, object]
) -> Path:
    """Write `area_<name>.geojson` (+ `area_<name>_access.geojson`) and register
    them in `areas.json`, the manifest the site reads to learn which areas exist."""
    region.web_data_dir.mkdir(parents=True, exist_ok=True)
    file, access_file = f"area_{name}.geojson", f"area_{name}_access.geojson"
    out = region.web_data_dir / file
    out.write_text(json.dumps(collection, ensure_ascii=False, separators=(",", ":")))
    (region.web_data_dir / access_file).write_text(
        json.dumps(access, ensure_ascii=False, separators=(",", ":"))
    )
    manifest_path = region.web_data_dir / "areas.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {"areas": []}
    manifest["areas"] = [a for a in manifest["areas"] if a["name"] != name] + [
        {"name": name, "file": file, "access": access_file, "generated": date.today().isoformat()}
    ]
    manifest["areas"].sort(key=lambda a: a["name"])
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
    return out


# The roads layer is for answering "can I get there": keep it to the
# surroundings of the places we actually rank, not the whole network.
SKI_ROADS_RADIUS_M = 12_000.0
SPOT_ROADS_RADIUS_M = 3_000.0


def access_geojson(
    net: RoadNet, crs: Any, near: Sequence[tuple[Point, float]] = ()
) -> dict[str, object]:
    """The roads that answer "how far can I get": those beyond the likely end of
    plowing and the last plowed stretch before them (see `RoadNet.display_mask`),
    around the given (point, radius) places when any are given, simplified to
    ~5 m in the metric CRS, then WGS84 with 5 decimals."""
    keep = net.display_mask()
    if near:
        around = shapely.union_all([p.buffer(r) for p, r in near])
        keep = keep & shapely.intersects(np.array(net.lines, dtype=object), around)
    lines = gpd.GeoSeries(net.lines, crs=crs).simplify(5.0).to_crs(4326)
    features = []
    for i, geom in enumerate(lines):
        if not keep[i] or geom.is_empty:
            continue
        mapped = shapely.geometry.mapping(shapely.set_precision(geom, 1e-5))
        features.append(
            {
                "type": "Feature",
                "geometry": mapped,
                "properties": {"w": net.access[i].value, "n": net.names[i], "g": net.gestion[i]},
            }
        )
    return {"type": "FeatureCollection", "features": features}


def run(region: Region, name: str, top: int = 25) -> Path:
    cpath, apath = candidates_path(region, name), attractors_path(region, name)
    npath = networks_path(region, name)
    for needed, step in ((cpath, "candidates"), (apath, "ski_networks"), (npath, "ski_networks")):
        if not needed.exists():
            raise FileNotFoundError(f"{needed} missing — run `{step} --name {name}` first")
    cands, attractors = load_candidates(cpath), load_attractors(apath)
    live = sum(a.weight > 0 for a in attractors)
    print(f"  {len(cands)} candidates, {len(attractors)} ski networks ({live} with snow)")
    picks = plan(cands, attractors, weights_for(attractors), top=top)
    for p in picks[:10]:
        print(f"    {p.rank:>2} {p.candidate.score:.2f} {p.candidate.id:<22} {_describe(p)}")
    out = region.output_dir / f"{name}.plan.gpx"
    out.write_text(to_gpx(picks, attractors))
    print(f"  wrote {out}")
    metric = gpd.GeoSeries(
        [Point(a.lon, a.lat) for a in attractors if a.weight > 0]
        + [Point(p.candidate.lon, p.candidate.lat) for p in picks],
        crs=4326,
    ).to_crs(region.lands_crs)
    n_ski = sum(a.weight > 0 for a in attractors)
    roads = access_geojson(
        load_access(access_path(region, name)),
        region.lands_crs,
        near=[(p, SKI_ROADS_RADIUS_M if k < n_ski else SPOT_ROADS_RADIUS_M) for k, p in enumerate(metric)],
    )
    web = write_web(
        region, name, to_web_geojson(picks, attractors, json.loads(npath.read_text())), roads
    )
    print(f"  wrote {web} + roads layer (+ areas.json) — shown by the site")
    return out
