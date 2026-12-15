"""Winter reach and discretion: classification rules, reach propagation along
the network, walk-in distances, and the building-based quiet score."""
from __future__ import annotations

import numpy as np
import pytest
from shapely.geometry import LineString, Point

from vanlife_pipeline.discretion import Buildings, discretion_score
from vanlife_pipeline.spots import WinterAccess as W
from vanlife_pipeline.winter import NOT_DRIVABLE, RoadNet, classify_segment


@pytest.mark.parametrize(
    ("gestion", "cls", "caract", "expected"),
    [
        ("Transports Québec", "Nationale", None, W.PLOWED),
        ("Transports Québec", "Collectrice de transit", None, W.PLOWED),
        ("Transports Québec", "Accès aux ressources", None, W.UNCERTAIN),
        ("Municipal", "Collectrice municipale", None, W.LIKELY),
        ("Municipal", "Locale", None, W.UNCERTAIN),  # until a dwelling vouches for it
        ("FORET", "Locale", None, W.UNCERTAIN),
        ("Privé", "Locale", None, W.UNLIKELY),
        ("Municipal", "Locale", "Chemin privé", W.UNLIKELY),
        ("Municipal", "Rue piétonne", None, W.UNLIKELY),
        (None, None, None, W.UNCERTAIN),
    ],
)
def test_segment_classes(gestion, cls, caract, expected):
    assert classify_segment(gestion, cls, caract) is expected


def seg(x0, y0, x1, y1):
    return LineString([(x0, y0), (x1, y1)])


def chain():
    """A -1km- B -1km- C -1km- D -2km- E, east to west; plus a stray road."""
    lines = [seg(0, 0, 1000, 0), seg(1000, 0, 2000, 0), seg(2000, 0, 3000, 0),
             seg(3000, 0, 5000, 0), seg(0, 9000, 1000, 9000)]
    access = [W.PLOWED, W.LIKELY, W.UNCERTAIN, W.UNCERTAIN, W.LIKELY]
    return RoadNet(lines, access, ["TQ", "M", "M", "FORET", "M"], ["Nationale", "Locale", "Locale", "Locale", "Locale"],
                   ["Route 132", "Rang 2", "Rang 3", "Chemin du Lac", "Stray"])


def test_reach_follows_likely_roads_from_the_provincial_network_and_stops_at_uncertain():
    net = chain()
    assert net.reach.tolist() == [True, True, False, False, False]


def test_a_likely_road_not_joined_to_the_plowed_network_is_not_in_reach():
    assert not chain().reach[4]


def test_a_place_on_the_plowed_road_walks_only_its_gap():
    ra = chain().locate(Point(500, 40))
    assert ra.winter is W.PLOWED and ra.road_name == "Route 132"
    assert ra.walk_in_m == pytest.approx(40)


def test_walk_in_counts_network_metres_from_where_plowing_ends():
    # Plowing ends at C (x=2000): 1 km of Rang 3 to D, then 1 km into Chemin du Lac.
    ra = chain().locate(Point(4000, 0))
    assert ra.winter is W.UNCERTAIN and ra.road_name == "Chemin du Lac"
    assert ra.walk_in_m == pytest.approx(2000, abs=5)


def test_walk_in_never_decreases_as_a_place_moves_away_along_the_road():
    net = chain()
    walks = [net.locate(Point(x, 0)).walk_in_m for x in (2200, 2600, 3200, 3800, 4600)]
    assert walks == sorted(walks) and walks[0] > 0


def test_off_the_known_network_a_place_is_at_best_uncertain():
    far = chain().locate(Point(500, 400), off_network_m=150)
    assert far.winter is W.UNCERTAIN and far.walk_in_m == pytest.approx(400)


def test_nothing_nearby_means_no_answer():
    assert chain().locate(Point(500, 50_000), max_gap_m=1500) is None


def test_without_any_provincial_road_nothing_is_reachable():
    net = RoadNet([seg(0, 0, 1000, 0)], [W.LIKELY], ["M"], ["Locale"], ["r"])
    assert not net.reach.any()
    assert net.locate(Point(500, 0)).walk_in_m == float("inf")


# --- discretion ------------------------------------------------------------------

def test_discretion_rises_with_distance_and_falls_with_crowding():
    scores = [discretion_score(d, 0) for d in (20, 100, 300, 1000, 2000)]
    assert scores == sorted(scores) and 0 <= scores[0] < 0.1 and scores[-1] > 0.99
    assert discretion_score(300, 0) > discretion_score(300, 5) > discretion_score(300, 20)


def test_buildings_exposure_reports_nearest_and_crowd():
    b = Buildings(np.array([[100.0, 0.0], [300.0, 0.0], [5000.0, 0.0]]))
    e = b.exposure(0.0, 0.0)
    assert e.nearest_m == pytest.approx(100) and e.within_500m == 2
    assert 0 < e.score < discretion_score(5000, 0)


def test_no_buildings_is_as_quiet_as_it_gets():
    assert Buildings(np.empty((0, 2))).exposure(0, 0).score > 0.99


def test_building_beside_a_line_marks_it_inhabited():
    b = Buildings(np.array([[500.0, 40.0]]))
    assert b.near_line(seg(0, 0, 1000, 0), radius_m=60)
    assert not b.near_line(seg(0, 500, 1000, 500), radius_m=60)


# --- Houses vouch for municipal roads (and only up to the last one) --------------

def local_chain(dwelling_edges):
    """Reach(TQ) -A- 1 km -B- 1 km -C- 1 km -D- 1 km -E; all municipal locals."""
    lines = [seg(0, 0, 1000, 0)] + [seg(1000 * i, 0, 1000 * (i + 1), 0) for i in range(1, 5)]
    access = [W.PLOWED] + [W.UNCERTAIN] * 4
    return RoadNet(lines, access, ["TQ"] + ["Municipal"] * 4, ["Nationale"] + ["Locale"] * 4,
                   ["132", "r1", "r2", "r3", "r4"], dwelling_edges=dwelling_edges)


def test_a_municipality_plows_the_whole_road_to_its_last_house_and_no_further():
    # no house beside r1 or r2 themselves, but one beside r3: r1-r3 are plowed, r4 is not
    net = local_chain([False, False, False, True, False])
    assert [a.value for a in net.access] == ["plowed", "likely", "likely", "likely", "uncertain"]
    assert net.reach.tolist() == [True, True, True, True, False]


def test_a_gap_between_houses_does_not_cut_the_reach_off():
    """The old per-segment rule marked r2 uncertain between two inhabited
    segments, which stranded everything behind it."""
    net = local_chain([False, True, False, True, False])
    assert net.access[2] is W.LIKELY and net.reach[3]


def test_no_house_no_promotion():
    net = local_chain([False] * 5)
    assert [a.value for a in net.access][1:] == ["uncertain"] * 4 and not net.reach[1:].any()


def test_a_house_on_a_road_nothing_plowed_reaches_promotes_nothing():
    lines = [seg(0, 0, 1000, 0), seg(5000, 0, 6000, 0)]
    net = RoadNet(lines, [W.PLOWED, W.UNCERTAIN], ["TQ", "Municipal"], ["Nationale", "Locale"],
                  ["132", "island"], dwelling_edges=[False, True])
    assert net.access[1] is W.UNCERTAIN


def test_forest_roads_are_never_promoted_by_houses_beside_them():
    lines = [seg(0, 0, 1000, 0), seg(1000, 0, 2000, 0)]
    net = RoadNet(lines, [W.PLOWED, W.UNCERTAIN], ["TQ", "FORET"], ["Nationale", "Locale"],
                  ["132", "forest"], dwelling_edges=[False, True])
    assert net.access[1] is W.UNCERTAIN


# --- Ferries are not roads --------------------------------------------------------

def test_ferries_and_pedestrian_streets_are_not_drivable():
    assert {"Liaison maritime", "Rue piétonne"} <= NOT_DRIVABLE


def test_build_road_net_drops_ferries_so_the_river_cannot_be_walked_across():
    import geopandas as gpd

    from vanlife_pipeline.steps.access import build_road_net

    roads = gpd.GeoDataFrame(
        {
            "NomRte": ["132", "Traversier", "Rang"],
            "NoRte": ["132", "", ""],
            "ClsRte": ["Nationale", "Liaison maritime", "Locale"],
            "CaractRte": [None, None, None],
            "Gestion": ["Transports Québec", "Privé", "FORET"],
        },
        geometry=[seg(0, 0, 1000, 0), seg(1000, 0, 1000, 50_000), seg(1000, 50_000, 3000, 50_000)],
        crs="EPSG:3857",
    )
    net = build_road_net(roads, Buildings(np.empty((0, 2))))
    assert net.names == ["132", "Rang"]
    # The forest road across the river is unreachable on foot: it must not
    # borrow a 50 km "walk" through the ferry.
    assert net.locate(Point(2000, 50_000)).walk_in_m == float("inf")


# --- What the map draws -----------------------------------------------------------

def test_display_keeps_the_plowing_frontier_not_the_whole_network():
    net = local_chain([False, False, False, True, False])
    #   plowed, likely, likely, likely | uncertain
    show = net.display_mask().tolist()
    assert show == [False, False, False, True, True]  # last plowed stretch + what lies beyond


def test_display_drops_unconnected_and_far_roads():
    lines = [seg(0, 0, 1000, 0), seg(1000, 0, 30_000, 0), seg(0, 90_000, 1000, 90_000)]
    net = RoadNet(lines, [W.PLOWED, W.UNCERTAIN, W.UNCERTAIN], ["TQ", "FORET", "FORET"],
                  ["Nationale", "Locale", "Locale"], ["132", "long", "island"])
    assert net.display_mask(max_walk_m=15_000).tolist() == [True, True, False]
