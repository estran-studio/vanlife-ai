"""Level-0 candidates: what each producer keeps and drops, and that assembly
never lets a masked or unreachable place through."""
from __future__ import annotations

import geopandas as gpd
import pytest
from shapely.geometry import LineString, Point, Polygon, box

from vanlife_pipeline.invariants import InvariantError, assert_clean
from vanlife_pipeline.spots import Candidate, Signal, Tenure
from vanlife_pipeline.steps import candidates as cd

CRS = "EPSG:3857"
# A point inside xx-test's bbox [-30,40,-29,41], in metres.
ORIGIN = gpd.GeoSeries([Point(-29.5, 40.5)], crs=4326).to_crs(CRS).iloc[0]


def sq(dx, dy, side=100.0):
    return Polygon(
        [
            (ORIGIN.x + dx, ORIGIN.y + dy),
            (ORIGIN.x + dx + side, ORIGIN.y + dy),
            (ORIGIN.x + dx + side, ORIGIN.y + dy + side),
            (ORIGIN.x + dx, ORIGIN.y + dy + side),
        ]
    )


def ln(dx0, dy0, dx1, dy1):
    return LineString([(ORIGIN.x + dx0, ORIGIN.y + dy0), (ORIGIN.x + dx1, ORIGIN.y + dy1)])


def frame(rows, geoms):
    return gpd.GeoDataFrame(rows, geometry=geoms, crs=CRS)


def test_other_tags_parse_the_hstore_gdal_emits():
    tags = cd.parse_other_tags('"access"=>"private","name:fr"=>"Carrière \\"Nord\\""')
    assert tags["access"] == "private" and tags["name:fr"] == 'Carrière \\"Nord\\"'
    assert cd.parse_other_tags(None) == {}


def test_quarries_drop_private_and_tiny_and_keep_stable_ids():
    q = frame(
        {
            "osm_id": [None, None, None, 77],
            "osm_way_id": [1, 2, 3, None],
            "name": ["open", "gated", "speck", "rel"],
            "other_tags": [None, '"access"=>"private"', None, '"resource"=>"gravel"'],
        },
        [sq(0, 0), sq(500, 0), sq(900, 0, side=10), sq(1500, 0, side=300)],
    )
    got = {r.id: r for r in cd.quarry_raws(q, min_area_m2=500)}
    assert set(got) == {"quarry-w1", "quarry-r77"}
    assert got["quarry-r77"].props["resource"] == "gravel"
    assert all(r.signal is Signal.QUARRY for r in got.values())


def test_rail_point_is_on_the_grade_where_it_meets_the_road_and_far_grades_drop():
    roads = ln(0, 0, 0, 5000)
    rail = frame(
        {
            "osm_id": [10, 11],
            "name": [None, None],
            "railway": ["abandoned", "disused"],
            "other_tags": [None, None],
        },
        [ln(100, 1000, 3000, 1000), ln(2000, 2000, 4000, 2000)],  # 100 m off / 2 km off
    )
    (r,) = cd.rail_raws(rail, roads, max_gap_m=300)
    assert r.id == "rail-10" and r.signal is Signal.ABANDONED_RAIL
    assert round(r.point.x - ORIGIN.x) == 100 and round(r.point.y - ORIGIN.y) == 1000
    assert round(r.gap_m or -1) == 100


def test_track_entries_need_a_long_enough_network_within_reach_of_a_road():
    access = ln(0, 0, 0, 5000)
    tracks = frame(
        {"osm_id": [1, 2, 3], "highway": ["track"] * 3},
        [
            ln(150, 1000, 1150, 1000),     # 1 km, 150 m from the road: kept
            ln(150, 3000, 250, 3000),      # 100 m: below min_km
            ln(3000, 4000, 4500, 4000),    # long but 3 km from any road
        ],
    )
    (r,) = cd.track_entry_raws(tracks, access, max_gap_m=300, min_km=0.3)
    assert r.id == "track-1" and round(r.gap_m or -1) == 150
    assert r.signal is Signal.TRACK


def _finalize(xx_test, raws, *, public, mask, roads=None, max_road_m=300.0):
    return cd.finalize(
        raws,
        region=xx_test,
        crs=CRS,
        roads_m=roads if roads is not None else ln(-5000, 0, 5000, 0),
        public_wgs=public,
        mask_wgs=mask,
        max_road_m=max_road_m,
        min_sep_m=150.0,
    )


NOWHERE = Point(0, 0).buffer(1e-6)  # an empty-ish WGS84 polygon far from the test box


def _raw(id, dx, dy, signal=Signal.TRACK, gap=None):
    return cd.Raw(id, Point(ORIGIN.x + dx, ORIGIN.y + dy), signal, {}, gap)


def test_a_candidate_inside_the_mask_is_never_emitted(xx_test):
    mask = box(-29.6, 40.4, -29.4, 40.6)  # covers ORIGIN
    out = _finalize(
        xx_test,
        [_raw("in", 0, 0, gap=10.0), _raw("out", 30_000, 0, gap=10.0)],
        public=NOWHERE,
        mask=mask,
    )
    assert [c.id for c in out] == ["out"]


def test_unreachable_candidates_are_dropped_not_flagged(xx_test):
    out = _finalize(
        xx_test, [_raw("near", 0, 100), _raw("far", 0, 2000)], public=NOWHERE, mask=NOWHERE
    )
    assert [c.id for c in out] == ["near"]
    assert out[0].road_distance_m == pytest.approx(100, abs=1)


def test_a_pit_beside_a_track_entry_keeps_only_the_stronger_signal(xx_test):
    out = _finalize(
        xx_test,
        [
            _raw("track-1", 0, 50, Signal.TRACK, gap=50.0),
            _raw("quarry-w1", 60, 50, Signal.QUARRY, gap=50.0),
            _raw("track-2", 5000, 50, Signal.TRACK, gap=50.0),
        ],
        public=NOWHERE,
        mask=NOWHERE,
    )
    assert sorted(c.id for c in out) == ["quarry-w1", "track-2"]


def test_tenure_is_crown_on_public_land_and_the_region_default_elsewhere(xx_test):
    public = box(-29.6, 40.4, -29.4, 40.6)
    out = {
        c.id: c
        for c in _finalize(
            xx_test,
            [_raw("on", 0, 100, gap=100.0), _raw("off", 30_000, 100, gap=100.0)],
            public=public,
            mask=NOWHERE,
        )
    }
    assert out["on"].tenure is Tenure.CROWN
    assert out["off"].tenure is xx_test.land_tenure.default
    assert out["off"].tenure is not Tenure.CROWN


def test_the_invariant_net_catches_a_masked_candidate_that_slips_through():
    """finalize filters by mask; VL-4 is the second line if a producer ever
    bypasses it."""
    c = Candidate("x", -29.5, 40.5, Signal.QUARRY, road_distance_m=10.0, region_id="xx-test")
    with pytest.raises(InvariantError, match="VL-4"):
        assert_clean([c], exclusion=box(-29.6, 40.4, -29.4, 40.6))


def test_candidate_records_round_trip_through_jsonl(tmp_path):
    c = Candidate(
        "quarry-w1", -29.5, 40.5, Signal.QUARRY, Tenure.CROWN, 12.5, None, "xx-test",
        {"name": "Carrière Nord", "area_m2": 900},
    )
    path = tmp_path / "a.candidates.jsonl"
    cd.save_candidates([c], path)
    assert cd.load_candidates(path) == [c]
