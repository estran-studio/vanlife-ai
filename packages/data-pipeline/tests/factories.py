"""Builders for test data.

Plain functions, not fixtures: hypothesis rightly refuses function-scoped
fixtures under `@given`, since they are not reset between generated inputs.
"""
from __future__ import annotations

import itertools

from vanlife_pipeline.spots import Candidate, Signal, Tenure

_COUNTER = itertools.count(1)


def build_candidate(
    lon: float = -29.5,
    lat: float = 40.5,
    *,
    id: str | None = None,
    signal: Signal = Signal.QUARRY,
    tenure: Tenure = Tenure.CROWN,
    road_distance_m: float | None = 50.0,
    score: float | None = None,
) -> Candidate:
    """Build a candidate with sane defaults, so a test states only what it is
    about. A plain function, not a fixture: hypothesis rightly refuses
    function-scoped fixtures under `@given`, since they are not reset between
    generated inputs.
    """
    return Candidate(
        id=id or f"c{next(_COUNTER)}",
        lon=lon,
        lat=lat,
        signal=signal,
        tenure=tenure,
        road_distance_m=road_distance_m,
        score=score,
        region_id="xx-test",
    )
