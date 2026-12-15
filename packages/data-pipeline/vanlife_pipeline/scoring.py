"""The contextual scoring engine — the core of the product.

`tests/test_scoring_spec.py` is the executable half of this contract.

A spot has no intrinsic worth. An ordinary gravel pit 2 km from a hike you
want to do beats a beautiful clearing 40 km from anything. So the score is a
function of the candidate AND the trip — never of the candidate alone.

The metamorphic properties the implementation must satisfy (each one is a test
in `test_scoring_spec.py`, because none of them requires knowing the correct
score for any given spot):

  SC-1  Range        — every returned score is in [0,1].
  SC-2  Determinism  — same inputs, same outputs, always.
  SC-3  Attractor monotonicity — moving a candidate closer to an attractor
        (all else equal) never lowers its score.
  SC-4  Weight monotonicity — raising an attractor's weight never lowers the
        score of the candidate nearest it.
  SC-5  Signal ordering — with identical geography, a candidate with a
        stronger `Signal` never scores below a weaker one.
  SC-6  Tenure ordering — with identical geography, CROWN never scores below
        PRIVATE_TITLE.
  SC-7  Preservation  — scoring returns exactly one scored record per input
        candidate, with id, coordinates, signal and tenure unchanged.
  SC-8  Empty attractors — scoring with no attractors still returns valid
        scores (falls back to intrinsic terms), it does not crash or zero out.
  SC-9  Discretion monotonicity — more discretion (all else equal) never lowers
        the score.
  SC-10 Winter ordering — with the winter term on, a better winter class never
        scores below a worse one, and a longer walk-in never scores higher.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace

from .invariants import haversine_m
from .spots import Attractor, Candidate, Signal, Tenure, WinterAccess

# Distance at which the access term has decayed to ~37%: a pull-in within a few
# hundred metres of a road is "easy", kilometres of track is not.
ACCESS_DECAY_M = 300.0
# A candidate with no recorded road distance is neither rewarded nor punished.
ACCESS_UNKNOWN = 0.5
# Walk from where plowing likely ends at which the winter term has decayed to ~37%.
WALK_IN_DECAY_M = 2500.0
# Unknown discretion / winter access: neither rewarded nor punished.
NEUTRAL = 0.5


@dataclass(frozen=True)
class ScoreWeights:
    """Per-trip tuning. Lives in YAML so it can be changed without code.

    Deliberately not normalized here: the implementation normalizes, so a
    partial override in region.yaml stays meaningful.
    """
    attractor: float = 0.40
    signal: float = 0.25
    tenure: float = 0.20
    access: float = 0.15
    # How unobserved the place is (buildings around it). A general rating.
    discretion: float = 0.15
    # Can a van get there in winter. Off by default; `plan` turns it on when
    # there is snow to ski on.
    winter: float = 0.0
    # Distance at which an attractor's pull has decayed to ~37% (1/e).
    attractor_decay_m: float = 15_000.0

    def __post_init__(self) -> None:
        terms = (self.attractor, self.signal, self.tenure, self.access, self.discretion, self.winter)
        if any(w < 0 or math.isnan(w) for w in terms) or not any(w > 0 for w in terms):
            raise ValueError(f"weights must be non-negative with at least one > 0: {terms}")
        if self.attractor_decay_m <= 0:
            raise ValueError("attractor_decay_m must be positive")


def _attractor_term(c: Candidate, attractors: Sequence[Attractor], decay_m: float) -> float:
    """Saturating sum of each attractor's pull, in [0,1).

    1 - exp(-Σ w·exp(-d/decay)): every attractor's pull falls with distance and
    rises with weight, so the sum does too (SC-3, SC-4), and saturation keeps
    a crowded area from exceeding 1.
    """
    pull = sum(
        a.weight * math.exp(-haversine_m(c.lon, c.lat, a.lon, a.lat) / decay_m)
        for a in attractors
        if a.weight > 0
    )
    return 1.0 - math.exp(-pull)


def _access_term(c: Candidate) -> float:
    if c.road_distance_m is None:
        return ACCESS_UNKNOWN
    return math.exp(-max(c.road_distance_m, 0.0) / ACCESS_DECAY_M)


def _discretion_term(c: Candidate) -> float:
    return NEUTRAL if c.discretion is None else min(1.0, max(0.0, c.discretion))


def _winter_term(c: Candidate) -> float:
    """Confidence the van gets there, discounted by the walk from where the
    plowing likely ends. Unknown access is neutral; a road no plowed network
    reaches (no walk-in distance) counts for half."""
    if c.winter is None:
        return NEUTRAL
    base = WinterAccess.score(c.winter)
    if c.walk_in_m is None:
        return base if c.winter is WinterAccess.PLOWED else base * 0.5
    return base * math.exp(-max(c.walk_in_m, 0.0) / WALK_IN_DECAY_M)


def score_candidates(
    candidates: Sequence[Candidate],
    attractors: Sequence[Attractor] = (),
    weights: ScoreWeights = ScoreWeights(),
) -> list[Candidate]:
    """Return the candidates with `score` set, ranked best-first.

    The score is the weight-normalised mean of four terms, each in [0,1]:
    attractor pull, signal strength, tenure (1 - risk) and road access. With no
    attractors the attractor term is dropped and the rest renormalised, so
    aimless travel still spreads scores over the full range (SC-8). Ties break
    on id so output order is deterministic (SC-2).
    """
    scored: list[Candidate] = []
    use_attractors = any(a.weight > 0 for a in attractors) and weights.attractor > 0
    for c in candidates:
        terms = [
            (weights.signal, Signal.rank(c.signal)),
            (weights.tenure, 1.0 - Tenure.risk(c.tenure)),
            (weights.access, _access_term(c)),
            (weights.discretion, _discretion_term(c)),
            (weights.winter, _winter_term(c)),
        ]
        if use_attractors:
            terms.append(
                (weights.attractor, _attractor_term(c, attractors, weights.attractor_decay_m))
            )
        total = sum(w for w, _ in terms)
        score = sum(w * t for w, t in terms) / total if total > 0 else 0.0
        scored.append(replace(c, score=min(1.0, max(0.0, score))))
    return sorted(scored, key=lambda c: (-(c.score or 0.0), c.id))
