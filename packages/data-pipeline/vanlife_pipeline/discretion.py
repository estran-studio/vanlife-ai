"""Discretion: how unobserved a place is, from the buildings around it.

A gravel pit with a house 40 m away is not somewhere to sleep quietly; one
with nothing within a kilometre is. The score combines the distance to the
nearest building with how many there are within 500 m:

    discretion = (1 - exp(-nearest / 250 m)) * exp(-n_within_500m / 8)

in [0,1], 1 = alone. It is a heuristic to be tuned against labelled nights
(D-004), not a measurement. Buildings are OSM's, which undercounts remote
camps — a quiet score is evidence of no *mapped* neighbour.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
import shapely
from shapely.geometry import LineString, Point

NEAREST_SCALE_M = 250.0
CROWD_RADIUS_M = 500.0
CROWD_SCALE = 8.0
SEARCH_CAP_M = 2000.0  # beyond this "nothing near" is as good as it gets


def discretion_score(nearest_m: float, within_radius: int) -> float:
    nearest = min(max(nearest_m, 0.0), SEARCH_CAP_M)
    return (1.0 - math.exp(-nearest / NEAREST_SCALE_M)) * math.exp(-within_radius / CROWD_SCALE)


@dataclass(frozen=True)
class Exposure:
    nearest_m: float
    within_500m: int
    score: float


class Buildings:
    """Building positions in a metric CRS, indexed for radius queries."""

    def __init__(self, xy: npt.NDArray[np.float64]) -> None:
        self.xy = xy.reshape(-1, 2)
        self._tree = shapely.STRtree(shapely.points(self.xy)) if len(self.xy) else None

    def __len__(self) -> int:
        return len(self.xy)

    def exposure(self, x: float, y: float) -> Exposure:
        if self._tree is None:
            return Exposure(SEARCH_CAP_M, 0, discretion_score(SEARCH_CAP_M, 0))
        here = Point(x, y)
        idx, dist = self._tree.query_nearest(
            here, max_distance=SEARCH_CAP_M, return_distance=True, all_matches=False
        )
        nearest_m = float(dist[0]) if len(idx) else SEARCH_CAP_M
        n = len(self._tree.query(here, predicate="dwithin", distance=CROWD_RADIUS_M))
        return Exposure(nearest_m, n, discretion_score(nearest_m, n))

    def near_line(self, line: LineString, radius_m: float = 60.0) -> bool:
        """Is any building within `radius_m` of the line?"""
        if self._tree is None:
            return False
        return len(self._tree.query(line, predicate="dwithin", distance=radius_m)) > 0
