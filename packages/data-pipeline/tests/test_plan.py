"""Sleep+ski planning: snow gates the pull, the pull reorders sleep spots, and
the GPX says what we do not know."""
from __future__ import annotations

import json

import geopandas as gpd
import gpxpy
from shapely.geometry import Point

from vanlife_pipeline.spots import Attractor, Candidate, Signal, Tenure
from vanlife_pipeline.steps import plan as pl
from vanlife_pipeline.steps.ski_networks import (
    FULL_DAY_KM,
    FULL_SNOW_CM,
    Network,
    attractor_weight,
    to_attractors,
)


def net(km=15.0, snow_entry=30.0, snow_high=30.0, cid=1, lon=-68.0, lat=48.3):
    return Network(
        cid=cid, km=km, gap_m=0.0, dist_km=10.0, entry=Point(lon, lat), high=None,
        z_min=None, z_max=None, snow_entry_cm=snow_entry, snow_high_cm=snow_high,
        geometry=Point(lon, lat).buffer(0.001),
    )


def test_no_snow_means_no_pull_and_unknown_snow_is_not_snow():
    assert attractor_weight(net(snow_entry=0, snow_high=0)) == 0.0
    assert attractor_weight(net(snow_entry=None, snow_high=None)) == 0.0


def test_weight_saturates_and_scales_with_snow_and_length():
    full = attractor_weight(net(km=FULL_DAY_KM, snow_entry=FULL_SNOW_CM, snow_high=FULL_SNOW_CM))
    assert full == 1.0
    assert attractor_weight(net(km=100, snow_entry=300, snow_high=300)) == 1.0
    assert 0 < attractor_weight(net(km=5)) < attractor_weight(net(km=10)) < full
    assert attractor_weight(net(snow_entry=10, snow_high=10)) < full


def test_attractors_sit_at_the_start_of_the_network():
    (a,) = to_attractors([net(lon=-68.1, lat=48.2)])
    assert (a.lon, a.lat, a.kind, a.id) == (-68.1, 48.2, "ski", "ski-1")
    assert a.props["km"] == 15.0


def _c(id, lon, lat, **kw):
    kw.setdefault("signal", Signal.QUARRY)
    kw.setdefault("tenure", Tenure.CROWN)
    kw.setdefault("road_distance_m", 50.0)
    return Candidate(id, lon, lat, region_id="ca-qc", **kw)


NEAR_SKI, FAR_FROM_SKI = _c("near", -68.0, 48.31), _c("far", -68.0, 48.9)


def test_snow_pulls_the_spot_nearest_the_skiing_to_the_top():
    snowy = [Attractor("ski-1", -68.0, 48.3, "ski", 1.0, {"km": 12, "snow_entry_cm": 25})]
    picks = pl.plan([FAR_FROM_SKI, NEAR_SKI], snowy)
    assert [p.candidate.id for p in picks] == ["near", "far"]
    assert picks[0].ski is not None and picks[0].ski_km < 5


def test_a_snowless_network_is_ignored_when_naming_the_nearest_ski():
    bare = [Attractor("ski-1", -68.0, 48.3, "ski", 0.0, {"km": 12, "snow_entry_cm": 0})]
    picks = pl.plan([NEAR_SKI], bare)
    assert picks[0].ski is None


def test_gpx_names_unknown_tenure_and_lists_snowy_ski_starts_only():
    attractors = [
        Attractor("ski-1", -68.0, 48.3, "ski", 0.8, {"km": 12, "snow_entry_cm": 25}),
        Attractor("ski-2", -68.5, 48.5, "ski", 0.0, {"km": 9, "snow_entry_cm": 0}),
    ]
    unknown = _c("u", -68.0, 48.31, tenure=Tenure.UNKNOWN)
    xml = pl.to_gpx(pl.plan([unknown], attractors), attractors)
    wpts = gpxpy.parse(xml).waypoints
    sleep = [w for w in wpts if w.symbol == "Campground"]
    ski = [w for w in wpts if w.symbol == "Skiing Area"]
    assert len(sleep) == 1 and "INCONNUE" in sleep[0].comment
    assert [w.name.split()[1] for w in ski] == ["ski-1"]


def test_top_limits_the_waypoints():
    cands = [_c(f"c{i}", -68.0, 48.3 + i * 0.01) for i in range(10)]
    assert len(pl.plan(cands, [], top=4)) == 4


# --- What the site reads ------------------------------------------------------

def _web_collection():
    attractors = [
        Attractor("ski-1", -68.0, 48.3, "ski", 0.8, {"km": 12, "snow_entry_cm": 25}),
        Attractor("ski-2", -68.5, 48.5, "ski", 0.0, {"km": 9, "snow_entry_cm": 0}),
    ]
    picks = pl.plan([_c("quarry-w1", -68.0, 48.31, tenure=Tenure.UNKNOWN, props={"area_m2": 900})], attractors)
    networks = {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[-68, 48.3], [-68.01, 48.31]]},
             "properties": {"id": "ski-1", "km": 12}}
        ],
    }
    return pl.to_web_geojson(picks, attractors, networks)


def test_web_geojson_has_structured_sleep_spots_snowy_starts_and_tracks():
    feats = _web_collection()["features"]
    by_kind = {k: [f for f in feats if f["properties"]["kind"] == k] for k in ("sleep", "ski_start", "ski_network")}
    assert [len(v) for v in by_kind.values()] == [1, 1, 1]  # the snowless network is not a start
    sleep = by_kind["sleep"][0]["properties"]
    assert (sleep["rank"], sleep["signal"], sleep["tenure"], sleep["area_m2"]) == (1, "quarry", "unknown", 900)
    assert sleep["ski_id"] == "ski-1" and sleep["ski_snow_cm"] == 25 and sleep["ski_km_away"] < 5
    assert by_kind["ski_start"][0]["properties"]["id"] == "ski-1"


EMPTY_ROADS = {"type": "FeatureCollection", "features": []}


def test_writing_an_area_twice_keeps_one_manifest_entry_per_area(xx_test, tmp_path):
    region = xx_test.__class__(**{**xx_test.__dict__, "web_data_dir": tmp_path / "web"})
    pl.write_web(region, "b-area", _web_collection(), EMPTY_ROADS)
    pl.write_web(region, "a-area", _web_collection(), EMPTY_ROADS)
    pl.write_web(region, "b-area", _web_collection(), EMPTY_ROADS)
    manifest = json.loads((tmp_path / "web" / "areas.json").read_text())
    assert [a["name"] for a in manifest["areas"]] == ["a-area", "b-area"]
    assert (tmp_path / "web" / "area_b-area.geojson").exists()


# --- Winter access and discretion in the plan ------------------------------------

import numpy as np  # noqa: E402
from shapely.geometry import LineString  # noqa: E402

from vanlife_pipeline.discretion import Buildings  # noqa: E402
from vanlife_pipeline.spots import WinterAccess as W  # noqa: E402
from vanlife_pipeline.steps.candidates import annotate  # noqa: E402
from vanlife_pipeline.winter import RoadNet  # noqa: E402

CRS = "EPSG:3857"
ORIGIN = gpd.GeoSeries([Point(-68.0, 48.3)], crs=4326).to_crs(CRS).iloc[0]


def _net():
    def seg(x0, x1):
        return LineString([(ORIGIN.x + x0, ORIGIN.y), (ORIGIN.x + x1, ORIGIN.y)])

    return RoadNet([seg(0, 3000), seg(3000, 6000)], [W.PLOWED, W.UNCERTAIN],
                   ["TQ", "FORET"], ["Nationale", "Locale"], ["Route 132", "Chemin du Lac"])


def test_annotate_rates_discretion_from_buildings_and_winter_from_the_road():
    lon_lat = gpd.GeoSeries([Point(ORIGIN.x + 1500, ORIGIN.y), Point(ORIGIN.x + 5500, ORIGIN.y + 20)], crs=CRS).to_crs(4326)
    cands = [_c("on-132", lon_lat[0].x, lon_lat[0].y), _c("forest", lon_lat[1].x, lon_lat[1].y)]
    house_by_first = Buildings(np.array([[ORIGIN.x + 1500, ORIGIN.y + 40]]))
    on_132, forest = annotate(cands, crs=CRS, net=_net(), buildings=house_by_first)
    assert on_132.winter is W.PLOWED and on_132.walk_in_m < 5
    assert forest.winter is W.UNCERTAIN and forest.walk_in_m > 2500  # 3 km of Chemin du Lac to x=5500, from the reach end at 3000
    assert on_132.discretion < 0.2 < 0.9 < forest.discretion  # a house 40 m away vs nothing near
    assert on_132.props["nearest_building_m"] == 40 and forest.props["road_name"] == "Chemin du Lac"


def test_snow_turns_the_winter_term_on_and_lifts_the_plowed_spot():
    live = [Attractor("ski-1", -68.0, 48.3, "ski", 0.9)]
    dead = [Attractor("ski-1", -68.0, 48.3, "ski", 0.0)]
    assert pl.weights_for(live).winter > 0 == pl.weights_for(dead).winter
    plowed = _c("plowed", -68.0, 48.31, winter=W.PLOWED, walk_in_m=0)
    forest = _c("forest", -68.0, 48.31, winter=W.UNCERTAIN, walk_in_m=4000)
    assert [p.candidate.id for p in pl.plan([forest, plowed], live, pl.weights_for(live))] == ["plowed", "forest"]


def test_the_roads_layer_carries_each_segments_winter_class():
    fc = pl.access_geojson(_net(), CRS)
    assert [f["properties"]["w"] for f in fc["features"]] == ["plowed", "uncertain"]
    lon, lat = fc["features"][0]["geometry"]["coordinates"][0]
    assert -69 < lon < -67 and 48 < lat < 49


def test_the_roads_layer_can_be_limited_to_the_surroundings_of_ranked_places():
    def seg(x0, y0, x1, y1):
        return LineString([(ORIGIN.x + x0, ORIGIN.y + y0), (ORIGIN.x + x1, ORIGIN.y + y1)])

    # Plowed 132 to x=3 km; beyond it a forest road east, and another north.
    net = RoadNet([seg(0, 0, 3000, 0), seg(3000, 0, 6000, 0), seg(3000, 0, 3000, 9000)],
                  [W.PLOWED, W.UNCERTAIN, W.UNCERTAIN], ["TQ", "FORET", "FORET"],
                  ["Nationale", "Locale", "Locale"], ["132", "east", "north"])
    everything = pl.access_geojson(net, CRS)
    near_east = pl.access_geojson(net, CRS, near=[(Point(ORIGIN.x + 5500, ORIGIN.y), 1000.0)])
    assert {f["properties"]["n"] for f in everything["features"]} == {"132", "east", "north"}
    assert {f["properties"]["n"] for f in near_east["features"]} == {"east"}
