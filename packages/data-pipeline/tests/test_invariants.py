"""The invariants are the specification; these tests are its proof of life.

Written as properties rather than examples: none of them needs to know the
right answer for any particular spot, which is what makes them applicable to
a heuristic engine.
"""
from __future__ import annotations

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from shapely.geometry import box

from tests.factories import build_candidate as _c
from vanlife_pipeline import invariants as inv
from vanlife_pipeline.spots import Candidate, Signal, Tenure

BBOX = [-30.0, 40.0, -29.0, 41.0]

lons = st.floats(min_value=-30.0, max_value=-29.0, allow_nan=False, allow_infinity=False)
lats = st.floats(min_value=40.0, max_value=41.0, allow_nan=False, allow_infinity=False)


@st.composite
def candidates(draw, n_min=0, n_max=12):
    n = draw(st.integers(min_value=n_min, max_value=n_max))
    return [
        Candidate(
            id=f"c{i}",
            lon=draw(lons),
            lat=draw(lats),
            signal=draw(st.sampled_from(list(Signal))),
            tenure=draw(st.sampled_from(list(Tenure))),
            road_distance_m=draw(st.floats(0, 500, allow_nan=False)),
            score=draw(st.floats(0.0, 1.0, allow_nan=False)),
        )
        for i in range(n)
    ]


# --- haversine -------------------------------------------------------------

def test_haversine_is_zero_for_identical_points():
    assert inv.haversine_m(-29.5, 40.5, -29.5, 40.5) == pytest.approx(0.0, abs=1e-9)


def test_haversine_matches_known_degree_of_latitude():
    """One degree of latitude is ~111.2 km anywhere on the globe."""
    assert inv.haversine_m(0, 0, 0, 1) == pytest.approx(111_195, rel=0.001)


@given(lon1=lons, lat1=lats, lon2=lons, lat2=lats)
def test_haversine_is_symmetric(lon1, lat1, lon2, lat2):
    a = inv.haversine_m(lon1, lat1, lon2, lat2)
    b = inv.haversine_m(lon2, lat2, lon1, lat1)
    assert a == pytest.approx(b, rel=1e-9, abs=1e-6)


# --- VL-1 unique ids -------------------------------------------------------

@given(cands=candidates(n_min=1))
def test_generated_ids_are_unique(cands):
    assert inv.check_unique_ids(cands) == []


def test_duplicate_id_is_caught():
    dup = [_c(id="same"), _c(id="same")]
    violations = inv.check_unique_ids(dup)
    assert len(violations) == 1
    assert violations[0].rule == "VL-1/unique-id"


# --- VL-2 score range ------------------------------------------------------

@given(score=st.floats(0.0, 1.0, allow_nan=False))
def test_scores_inside_unit_range_pass(score):
    assert inv.check_scores_in_unit_range([_c(score=score)]) == []


@pytest.mark.parametrize("bad", [-0.001, 1.001, 42.0, float("nan"), -float("inf")])
def test_scores_outside_unit_range_are_caught(bad):
    assert len(inv.check_scores_in_unit_range([_c(score=bad)])) == 1


def test_unscored_candidate_is_not_a_violation():
    """Producers emit unscored candidates; scoring fills them in later."""
    assert inv.check_scores_in_unit_range([_c(score=None)]) == []


# --- VL-3 bbox -------------------------------------------------------------

@given(cands=candidates())
def test_candidates_generated_inside_the_bbox_pass(cands):
    assert inv.check_within_bbox(cands, BBOX) == []


@pytest.mark.parametrize(
    "lon,lat", [(-73.5, 46.5), (0.0, 0.0), (-29.5, 89.0), (180.0, 40.5)]
)
def test_candidate_outside_bbox_is_caught(lon, lat):
    """A CRS mixup throws points onto another continent — VL-3 is the tripwire."""
    violations = inv.check_within_bbox([_c(lon=lon, lat=lat)], BBOX)
    assert len(violations) == 1
    assert violations[0].rule == "VL-3/in-bbox"


# --- VL-4 hard exclusion ---------------------------------------------------

# A hard-exclusion polygon covering the middle of the test bbox (a "park").
EXCLUSION_SQUARE = box(-29.7, 40.3, -29.3, 40.7)


def test_candidate_inside_exclusion_is_caught():
    violations = inv.check_not_excluded([_c(lon=-29.5, lat=40.5)], EXCLUSION_SQUARE)
    assert len(violations) == 1
    assert violations[0].rule == "VL-4/not-excluded"


def test_candidate_outside_exclusion_passes():
    assert inv.check_not_excluded([_c(lon=-29.1, lat=40.9)], EXCLUSION_SQUARE) == []


def test_boundary_counts_as_excluded():
    """`covers` not `contains`: a point exactly on the park edge is in the park."""
    assert len(inv.check_not_excluded([_c(lon=-29.7, lat=40.5)], EXCLUSION_SQUARE)) == 1


def test_no_mask_checks_nothing():
    assert inv.check_not_excluded([_c()], None) == []


@given(cands=candidates())
def test_exclusion_never_reports_more_violations_than_candidates(cands):
    assert len(inv.check_not_excluded(cands, EXCLUSION_SQUARE)) <= len(cands)


# --- VL-5 reachable by road ------------------------------------------------

@given(d=st.floats(0, 200, allow_nan=False))
def test_candidate_within_range_passes(d):
    assert inv.check_near_road([_c(road_distance_m=d)], 200.0) == []


@given(d=st.floats(201, 10_000, allow_nan=False))
def test_candidate_beyond_range_is_caught(d):
    assert len(inv.check_near_road([_c(road_distance_m=d)], 200.0)) == 1


def test_unset_road_distance_is_a_violation():
    """Silence is not proof of reachability."""
    violations = inv.check_near_road([_c(road_distance_m=None)], 200.0)
    assert len(violations) == 1
    assert "not set" in violations[0].detail


# --- VL-6 deduplication ----------------------------------------------------

def test_identical_locations_are_caught():
    pair = [_c(lon=-29.5, lat=40.5), _c(lon=-29.5, lat=40.5)]
    assert len(inv.check_deduplicated(pair, 100.0)) == 1


def test_well_separated_candidates_pass():
    far = [_c(lon=-29.9, lat=40.1), _c(lon=-29.1, lat=40.9)]
    assert inv.check_deduplicated(far, 100.0) == []


@given(offset=st.floats(0.02, 0.5, allow_nan=False))
def test_separation_beyond_threshold_always_passes(offset):
    """0.02° of latitude is >2 km, comfortably past a 100 m threshold."""
    pair = [_c(lon=-29.5, lat=40.4), _c(lon=-29.5, lat=40.4 + offset)]
    assume(pair[1].lat <= 41.0)
    assert inv.check_deduplicated(pair, 100.0) == []


@settings(max_examples=50)
@given(cands=candidates(n_max=8))
def test_dedup_is_order_independent(cands):
    """Same set, different order, same verdict — otherwise the rule is a lottery."""
    forward = len(inv.check_deduplicated(cands, 150.0))
    backward = len(inv.check_deduplicated(list(reversed(cands)), 150.0))
    assert forward == backward


# --- check_all / assert_clean ---------------------------------------------

@given(cands=candidates())
def test_check_all_without_optional_inputs_runs_only_the_always_on_rules(cands):
    rules = {v.rule for v in inv.check_all(cands)}
    assert rules <= {"VL-1/unique-id", "VL-2/score-range"}


@given(cands=candidates())
def test_clean_output_raises_nothing(cands):
    inv.assert_clean(cands, bbox=BBOX, max_road_distance_m=500.0)


def test_assert_clean_raises_with_a_readable_message():
    bad = [_c(lon=0.0, lat=0.0, score=5.0)]
    with pytest.raises(inv.InvariantError) as excinfo:
        inv.assert_clean(bad, bbox=BBOX)
    message = str(excinfo.value)
    assert "VL-2/score-range" in message and "VL-3/in-bbox" in message


def test_violation_message_names_the_candidate():
    v = inv.check_within_bbox([_c(id="pit-7", lon=0.0, lat=0.0)], BBOX)[0]
    assert "pit-7" in str(v)
