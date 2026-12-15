"""Ski networks: clustering, access gap, mask subtraction, GPX contract.

Geometry is built in a metric CRS (EPSG:32198) around a real Matane-area
point so lon/lat round-trips are realistic. Network I/O is injected.
"""
from __future__ import annotations

import json
import shutil

import geopandas as gpd
import gpxpy
import pandas as pd
import pytest
import shapely
from shapely.geometry import LineString, Point, box

from vanlife_pipeline import area, geometry
from vanlife_pipeline.region import load_region
from vanlife_pipeline.steps import ski_networks as sn

CRS = "EPSG:32198"
ORIGIN = gpd.GeoSeries([Point(-67.5, 48.7)], crs=4326).to_crs(CRS).iloc[0]


def line(dx0, dy0, dx1, dy1):
    return LineString(
        [(ORIGIN.x + dx0, ORIGIN.y + dy0), (ORIGIN.x + dx1, ORIGIN.y + dy1)]
    )


def tracks(*lines):
    return gpd.GeoDataFrame({"highway": ["track"] * len(lines)}, geometry=list(lines), crs=CRS)


def test_clusters_join_nearby_segments_and_drop_short_networks():
    big = [line(0, 0, 2000, 0), line(2000, 10, 4000, 10)]  # 4 km, 10 m gap: one network
    short = [line(0, 20_000, 500, 20_000)]                # 0.5 km
    far_big = [line(0, 40_000, 3500, 40_000)]             # separate 3.5 km network
    found = geometry.cluster_networks(tracks(*big, *short, *far_big), min_km=3.0)
    assert [round(g.length) for _, g in found] == [4000, 3500]  # largest first
    assert [cid for cid, _ in found] == [1, 2]


def test_entry_is_the_network_point_nearest_a_road():
    net = line(0, 0, 5000, 0)
    road = line(5000, 800, 9000, 800)
    entry, gap = geometry.entry_point(net, road)
    assert (round(entry.x - ORIGIN.x), round(entry.y - ORIGIN.y)) == (5000, 0)
    assert round(gap) == 800


def _fetchers():
    def elevations(points):
        # height grows eastwards: the high point must be the easternmost sample
        return [round((p.x + 67.5) * 10_000) for p in points]

    def snow(points):
        return [0.123 if i % 2 == 0 else None for i, _ in enumerate(points)]

    return elevations, snow


def test_build_networks_reports_gap_elevation_and_snow_in_cm():
    elevations, snow = _fetchers()
    nets = sn.build_networks(
        tracks(line(0, 0, 4000, 0)),
        access_m=line(0, 300, 4000, 300),
        centre_m=ORIGIN,
        elevations=elevations,
        snow_depth_m=snow,
    )
    (n,) = nets
    assert round(n.gap_m) == 300 and round(n.km, 1) == 4.0
    assert n.z_max > n.z_min
    assert n.high.x > n.entry.x - 0.1  # high point is at the eastern end
    assert n.snow_entry_cm == 12  # 0.123 m -> cm
    assert n.snow_high_cm is None  # the fake reports no data for the second query point


def test_missing_elevation_does_not_invent_a_high_point():
    nets = sn.build_networks(
        tracks(line(0, 0, 4000, 0)),
        access_m=line(0, 300, 4000, 300),
        centre_m=ORIGIN,
        elevations=lambda pts: [None] * len(pts),
        snow_depth_m=lambda pts: [None] * len(pts),
    )
    (n,) = nets
    assert n.high is None and n.z_max is None and n.snow_entry_cm is None


def test_gpx_carries_one_track_and_start_waypoint_per_network():
    elevations, snow = _fetchers()
    nets = sn.build_networks(
        tracks(line(0, 0, 4000, 0), line(0, 30_000, 4000, 30_000)),
        access_m=line(0, 300, 4000, 300),
        centre_m=ORIGIN,
        elevations=elevations,
        snow_depth_m=snow,
    )
    parsed = gpxpy.parse(sn.to_gpx(nets))
    assert len(parsed.tracks) == 2
    assert sum("départ" in w.name for w in parsed.waypoints) == 2
    assert all(t.segments and t.segments[0].points for t in parsed.tracks)
    lon, lat = parsed.tracks[0].segments[0].points[0].longitude, parsed.tracks[0].segments[0].points[0].latitude
    assert -68 < lon < -67 and 48 < lat < 49  # WGS84, not metres


def test_tracks_inside_the_paid_mask_never_reach_a_network(tmp_path, fixture_regions_dir):
    """A réserve faunique track is not a spot, however well it clusters."""
    regions = tmp_path / "regions"
    shutil.copytree(fixture_regions_dir, regions)
    region = load_region("xx-test", regions_dir=regions)
    region.output_dir.mkdir(parents=True, exist_ok=True)
    region.web_data_dir.mkdir(parents=True, exist_ok=True)

    def wgs_line(lon0, lat0, lon1, lat1):
        return json.dumps(shapely.geometry.mapping(LineString([(lon0, lat0), (lon1, lat1)])))

    pd.DataFrame(
        {
            "osm_id": [1, 2],
            "highway": ["track", "track"],
            "geometry_json": [
                wgs_line(-29.9, 40.1, -29.8, 40.1),   # free
                wgs_line(-29.5, 40.5, -29.4, 40.5),   # inside the mask
            ],
        }
    ).to_parquet(region.output_dir / "discovery_zones.parquet")
    mask = gpd.GeoDataFrame(geometry=[box(-29.6, 40.4, -29.3, 40.6)], crs=4326)
    mask.to_file(region.web_data_dir / "paid_zones.geojson", driver="GeoJSON")

    window = box(-30, 40, -29, 41)
    got = area.load_tracks(region, window, area.load_mask(region, window))
    assert len(got) == 1
    assert got.to_crs(4326).geometry.iloc[0].bounds[0] == pytest.approx(-29.9)


def test_the_mask_is_grown_by_the_simplification_tolerance(tmp_path, fixture_regions_dir):
    """paid_zones simplifies polygons at `simplify_tolerance_m`, so a track just
    outside the shipped edge may be inside the real zone."""
    regions = tmp_path / "regions"
    shutil.copytree(fixture_regions_dir, regions)
    region = load_region("xx-test", regions_dir=regions)
    region.web_data_dir.mkdir(parents=True, exist_ok=True)
    box_m = box(-29.6, 40.4, -29.4, 40.6)
    gpd.GeoDataFrame(geometry=[box_m], crs=4326).to_file(
        region.web_data_dir / "paid_zones.geojson", driver="GeoJSON"
    )
    tol = region.step_config("paid_zones")["simplify_tolerance_m"]
    mask = area.load_mask(region, box(-30, 40, -29, 41))
    edge_lat = 40.5
    metres_per_deg_lon = 111_320 * 0.7604  # cos(40.5 deg)
    just_outside = Point(-29.4 + (tol * 0.5) / metres_per_deg_lon, edge_lat)
    well_outside = Point(-29.4 + (tol * 3) / metres_per_deg_lon, edge_lat)
    assert mask.covers(just_outside) and not mask.covers(well_outside)


def test_parse_near_rejects_garbage():
    assert area.parse_near("48.85, -67.53") == (48.85, -67.53)
    with pytest.raises(ValueError):
        area.parse_near("matane")
