"""The contextual scoring engine — the core of the product.

NOT YET IMPLEMENTED. This module is the written contract for milestone 003;
`tests/test_scoring_spec.py` holds the executable half. Implementing 003 means
making those spec tests pass and removing their `spec` marker.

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
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .spots import Attractor, Candidate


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
    # Distance at which an attractor's pull has decayed to ~37% (1/e).
    attractor_decay_m: float = 15_000.0


def score_candidates(
    candidates: Sequence[Candidate],
    attractors: Sequence[Attractor] = (),
    weights: ScoreWeights = ScoreWeights(),
) -> list[Candidate]:
    """Return the candidates with `score` set, ranked best-first.

    See the module docstring for the properties this must satisfy.
    """
    raise NotImplementedError("milestone 003 — see tests/test_scoring_spec.py")
