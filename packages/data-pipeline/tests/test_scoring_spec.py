"""Executable specification for the scoring engine (milestone 003, done).

Not one of these tests asserts a specific score. They assert *relations* —
which is the only way to specify a heuristic whose right answer nobody knows.
"""
from __future__ import annotations

import pytest

from vanlife_pipeline.scoring import ScoreWeights, score_candidates
from vanlife_pipeline.spots import Attractor, Candidate, Signal, Tenure


def _c(id: str, lon: float, lat: float, **kw) -> Candidate:
    kw.setdefault("signal", Signal.QUARRY)
    kw.setdefault("tenure", Tenure.CROWN)
    kw.setdefault("road_distance_m", 50.0)
    return Candidate(id=id, lon=lon, lat=lat, region_id="xx-test", **kw)


HIKE = Attractor(id="h1", lon=-29.5, lat=40.5, kind="hike", weight=1.0)


# SC-1 -----------------------------------------------------------------------

def test_sc1_every_score_is_in_unit_range():
    out = score_candidates([_c("a", -29.5, 40.6), _c("b", -29.9, 40.1)], [HIKE])
    assert all(c.score is not None and 0.0 <= c.score <= 1.0 for c in out)


# SC-2 -----------------------------------------------------------------------

def test_sc2_scoring_is_deterministic():
    cands = [_c("a", -29.5, 40.6), _c("b", -29.9, 40.1)]
    first = score_candidates(cands, [HIKE])
    second = score_candidates(cands, [HIKE])
    assert [(c.id, c.score) for c in first] == [(c.id, c.score) for c in second]


# SC-3 -----------------------------------------------------------------------

def test_sc3_moving_closer_to_an_attractor_never_lowers_the_score():
    far = score_candidates([_c("x", -29.5, 40.9)], [HIKE])[0]
    near = score_candidates([_c("x", -29.5, 40.55)], [HIKE])[0]
    assert near.score >= far.score


def test_sc3_holds_across_a_monotone_sweep():
    """Walk a candidate in toward the hike; the score must never dip."""
    scores = [
        score_candidates([_c("x", -29.5, lat)], [HIKE])[0].score
        for lat in (40.90, 40.80, 40.70, 40.60, 40.55, 40.51)
    ]
    assert scores == sorted(scores), f"non-monotone approach: {scores}"


# SC-4 -----------------------------------------------------------------------

def test_sc4_raising_an_attractor_weight_never_lowers_the_nearest_candidate():
    cand = [_c("x", -29.5, 40.52)]
    low = score_candidates(cand, [Attractor("h1", -29.5, 40.5, "hike", 0.5)])[0]
    high = score_candidates(cand, [Attractor("h1", -29.5, 40.5, "hike", 2.0)])[0]
    assert high.score >= low.score


# SC-5 -----------------------------------------------------------------------

@pytest.mark.parametrize(
    "stronger,weaker",
    [
        (Signal.QUARRY, Signal.TRACK),
        (Signal.ABANDONED_RAIL, Signal.LANDCOVER_BARE),
        (Signal.KNOWN_SPOT, Signal.QUARRY),
    ],
)
def test_sc5_stronger_signal_never_scores_lower(stronger, weaker):
    a = score_candidates([_c("a", -29.5, 40.6, signal=stronger)], [HIKE])[0]
    b = score_candidates([_c("b", -29.5, 40.6, signal=weaker)], [HIKE])[0]
    assert a.score >= b.score


# SC-6 -----------------------------------------------------------------------

def test_sc6_crown_never_scores_below_private_title():
    crown = score_candidates([_c("a", -29.5, 40.6, tenure=Tenure.CROWN)], [HIKE])[0]
    private = score_candidates([_c("b", -29.5, 40.6, tenure=Tenure.PRIVATE_TITLE)], [HIKE])[0]
    assert crown.score >= private.score


def test_sc6_tenure_is_a_score_not_a_filter():
    """A private-title candidate is ranked down, never dropped — the hard bar
    is the exclusion mask, and it lives in invariants.py."""
    out = score_candidates([_c("p", -29.5, 40.6, tenure=Tenure.PRIVATE_TITLE)], [HIKE])
    assert len(out) == 1


# SC-7 -----------------------------------------------------------------------

def test_sc7_scoring_preserves_every_candidate_and_its_identity():
    cands = [_c("a", -29.5, 40.6), _c("b", -29.9, 40.1, signal=Signal.TRACK)]
    out = score_candidates(cands, [HIKE])
    assert len(out) == len(cands)
    by_id = {c.id: c for c in out}
    assert set(by_id) == {"a", "b"}
    for original in cands:
        got = by_id[original.id]
        assert (got.lon, got.lat) == (original.lon, original.lat)
        assert got.signal == original.signal and got.tenure == original.tenure


def test_sc7_output_is_ranked_best_first():
    out = score_candidates([_c("far", -29.9, 40.95), _c("near", -29.5, 40.51)], [HIKE])
    assert [c.id for c in out] == ["near", "far"]
    assert out[0].score >= out[1].score


# SC-8 -----------------------------------------------------------------------

def test_sc8_scoring_without_attractors_still_produces_valid_scores():
    """Aimless travel is the default mode — no itinerary, no attractors."""
    out = score_candidates([_c("a", -29.5, 40.6), _c("b", -29.9, 40.1)])
    assert all(c.score is not None and 0.0 <= c.score <= 1.0 for c in out)


def test_sc8_intrinsic_terms_still_rank_without_attractors():
    out = score_candidates(
        [_c("pit", -29.5, 40.6, signal=Signal.QUARRY),
         _c("trk", -29.5, 40.6, signal=Signal.TRACK)]
    )
    assert [c.id for c in out] == ["pit", "trk"]


def test_sc8_empty_input_returns_empty_output():
    assert score_candidates([], [HIKE]) == []


# Weights --------------------------------------------------------------------

def test_weights_are_overridable_per_trip():
    cands = [_c("a", -29.5, 40.9, signal=Signal.TRACK)]
    attractor_led = score_candidates(cands, [HIKE], ScoreWeights(attractor=0.9, signal=0.05))
    signal_led = score_candidates(cands, [HIKE], ScoreWeights(attractor=0.05, signal=0.9))
    assert attractor_led[0].score != signal_led[0].score


# SC-9 / SC-10 ---------------------------------------------------------------

from vanlife_pipeline.spots import WinterAccess  # noqa: E402

WINTER_ON = ScoreWeights(winter=0.3)


def test_sc9_more_discretion_never_lowers_the_score():
    scores = [
        score_candidates([_c("x", -29.5, 40.6, discretion=d)], [HIKE])[0].score
        for d in (0.0, 0.2, 0.5, 0.9, 1.0)
    ]
    assert scores == sorted(scores) and scores[0] < scores[-1]


def test_sc9_unknown_discretion_is_neutral_not_a_penalty():
    unknown = score_candidates([_c("x", -29.5, 40.6)], [HIKE])[0].score
    low = score_candidates([_c("x", -29.5, 40.6, discretion=0.0)], [HIKE])[0].score
    high = score_candidates([_c("x", -29.5, 40.6, discretion=1.0)], [HIKE])[0].score
    assert low < unknown < high


def test_sc10_better_winter_class_never_scores_lower():
    order = [WinterAccess.UNLIKELY, WinterAccess.UNCERTAIN, WinterAccess.LIKELY, WinterAccess.PLOWED]
    scores = [
        score_candidates([_c("x", -29.5, 40.6, winter=w, walk_in_m=0)], [HIKE], WINTER_ON)[0].score
        for w in order
    ]
    assert scores == sorted(scores) and scores[0] < scores[-1]


def test_sc10_a_longer_walk_in_never_scores_higher():
    scores = [
        score_candidates(
            [_c("x", -29.5, 40.6, winter=WinterAccess.LIKELY, walk_in_m=w)], [HIKE], WINTER_ON
        )[0].score
        for w in (0, 300, 1000, 3000, 8000)
    ]
    assert scores == sorted(scores, reverse=True) and scores[0] > scores[-1]


def test_winter_is_ignored_unless_asked_for():
    plowed = score_candidates([_c("x", -29.5, 40.6, winter=WinterAccess.PLOWED, walk_in_m=0)], [HIKE])[0]
    closed = score_candidates([_c("x", -29.5, 40.6, winter=WinterAccess.UNLIKELY, walk_in_m=9000)], [HIKE])[0]
    assert plowed.score == closed.score
