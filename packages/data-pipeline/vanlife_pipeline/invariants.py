"""Executable specification: the rules candidate output must always satisfy.

These are not test helpers. Pipeline steps call `assert_clean()` on their
output before writing it, so a violation fails the run rather than shipping a
bad GPX to someone parked in the dark. The test suite exercises the same
functions with generated data.

Every rule is stated so it can be checked without knowing the *right* answer —
which is the only kind of rule that applies to a heuristic scoring engine.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from .spots import Candidate

EARTH_RADIUS_M = 6_371_008.8


class InvariantError(AssertionError):
    """Raised by `assert_clean` when output violates the specification."""


@dataclass(frozen=True)
class Violation:
    rule: str
    detail: str
    candidate_id: str | None = None

    def __str__(self) -> str:
        where = f" [{self.candidate_id}]" if self.candidate_id else ""
        return f"{self.rule}{where}: {self.detail}"


def haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Great-circle distance in metres. Self-contained so the invariant core
    stays importable without the geo stack."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


# --- The rules -------------------------------------------------------------

def check_unique_ids(candidates: Sequence[Candidate]) -> list[Violation]:
    """VL-1 — ids identify a candidate across runs and files."""
    seen: set[str] = set()
    out: list[Violation] = []
    for c in candidates:
        if c.id in seen:
            out.append(Violation("VL-1/unique-id", "duplicate id", c.id))
        seen.add(c.id)
    return out


def check_scores_in_unit_range(candidates: Sequence[Candidate]) -> list[Violation]:
    """VL-2 — a set score is a comparable number in [0,1], never NaN."""
    out: list[Violation] = []
    for c in candidates:
        if c.score is None:
            continue
        if math.isnan(c.score) or not (0.0 <= c.score <= 1.0):
            out.append(Violation("VL-2/score-range", f"score={c.score!r}", c.id))
    return out


def check_within_bbox(
    candidates: Sequence[Candidate], bbox: Sequence[float]
) -> list[Violation]:
    """VL-3 — every candidate falls inside its region's declared bbox.

    This is the cheap tripwire for a mangled reprojection: a CRS mixup throws
    points into the ocean or onto another continent, and this catches it
    before anything downstream does.
    """
    west, south, east, north = bbox
    out: list[Violation] = []
    for c in candidates:
        if not (west <= c.lon <= east and south <= c.lat <= north):
            out.append(
                Violation("VL-3/in-bbox", f"({c.lon:.5f}, {c.lat:.5f}) outside {list(bbox)}", c.id)
            )
    return out


def check_not_excluded(
    candidates: Sequence[Candidate], exclusion: Any
) -> list[Violation]:
    """VL-4 — no candidate lies inside a hard-exclusion polygon.

    The safety invariant. `exclusion` is any shapely geometry (typically the
    union of parks, protected areas, Indigenous lands, military, and active
    private parcels). Passing None means "no mask supplied" and checks nothing.
    """
    if exclusion is None or getattr(exclusion, "is_empty", False):
        return []
    from shapely.geometry import Point  # local: keeps the module import-light

    out: list[Violation] = []
    for c in candidates:
        if exclusion.covers(Point(c.lon, c.lat)):
            out.append(Violation("VL-4/not-excluded", "inside hard-exclusion mask", c.id))
    return out


def check_near_road(
    candidates: Sequence[Candidate], max_distance_m: float
) -> list[Violation]:
    """VL-5 — a candidate you cannot drive to is not a candidate.

    Checks the recorded `road_distance_m`; producers are responsible for
    setting it. An unset distance is itself a violation — silence is not proof.
    """
    out: list[Violation] = []
    for c in candidates:
        if c.road_distance_m is None:
            out.append(Violation("VL-5/near-road", "road_distance_m not set", c.id))
        elif c.road_distance_m > max_distance_m:
            out.append(
                Violation(
                    "VL-5/near-road",
                    f"{c.road_distance_m:.0f} m > {max_distance_m:.0f} m",
                    c.id,
                )
            )
    return out


def check_deduplicated(
    candidates: Sequence[Candidate], min_separation_m: float
) -> list[Violation]:
    """VL-6 — two candidates closer than `min_separation_m` are one candidate.

    Without this, a single gravel pit mapped as three OSM ways becomes three
    waypoints, and the GPX turns into noise exactly where the signal is best.
    """
    out: list[Violation] = []
    ordered = sorted(candidates, key=lambda c: (c.lat, c.lon))
    for i, a in enumerate(ordered):
        for b in ordered[i + 1 :]:
            # Latitude is sorted, so once the north-south gap alone exceeds the
            # threshold no later candidate can be too close.
            if haversine_m(a.lon, a.lat, a.lon, b.lat) > min_separation_m:
                break
            if haversine_m(a.lon, a.lat, b.lon, b.lat) < min_separation_m:
                out.append(
                    Violation("VL-6/deduplicated", f"within {min_separation_m:.0f} m of {b.id}", a.id)
                )
    return out


# --- Aggregation -----------------------------------------------------------

def check_all(
    candidates: Sequence[Candidate],
    *,
    bbox: Sequence[float] | None = None,
    exclusion: Any = None,
    max_road_distance_m: float | None = None,
    min_separation_m: float | None = None,
) -> list[Violation]:
    """Run every rule whose inputs were supplied. Rules needing data you did
    not pass are skipped, not silently passed — the caller decides coverage."""
    out: list[Violation] = []
    out += check_unique_ids(candidates)
    out += check_scores_in_unit_range(candidates)
    if bbox is not None:
        out += check_within_bbox(candidates, bbox)
    if exclusion is not None:
        out += check_not_excluded(candidates, exclusion)
    if max_road_distance_m is not None:
        out += check_near_road(candidates, max_road_distance_m)
    if min_separation_m is not None:
        out += check_deduplicated(candidates, min_separation_m)
    return out


def assert_clean(candidates: Sequence[Candidate], **kwargs: Any) -> None:
    """Fail the pipeline run on any violation. Call before writing output."""
    violations = check_all(candidates, **kwargs)
    if violations:
        shown = "\n  ".join(str(v) for v in violations[:20])
        more = f"\n  … and {len(violations) - 20} more" if len(violations) > 20 else ""
        raise InvariantError(
            f"{len(violations)} invariant violation(s) in {len(candidates)} candidates:\n  {shown}{more}"
        )


def format_violations(violations: Iterable[Violation]) -> str:
    return "\n".join(str(v) for v in violations)
