"""Winter reach of the road network: which roads a van can plausibly use in
winter, and how far from them a place sits.

No dataset says which Québec roads are plowed. This module estimates it from
two things we do have: who manages a road (AQréseau `Gestion` / `ClsRte`) and
whether people live along it (a municipality plows for its residents, so
plowing tends to stop at the last house). The result is a confidence class per
segment (`spots.WinterAccess`), the *reach* — every segment connected to the
provincial network through roads at least `LIKELY` — and for any point the
walking distance from where that reach ends.

It is an estimate. Forest roads are `UNCERTAIN`, never `PLOWED`; the model is
meant to be corrected by the traveller's own observations.
"""
from __future__ import annotations

import heapq
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
import shapely
from shapely.geometry import LineString, Point

from .spots import WinterAccess

TQ = "Transports Québec"
# Provincial classes the ministry plows as a matter of course.
PROVINCIAL_PLOWED = frozenset({"Autoroute", "Nationale", "Régionale", "Collectrice de transit", "Artère"})
# Municipal classes that carry through-traffic: plowed in practice.
MUNICIPAL_ARTERIES = frozenset(
    {"Collectrice municipale", "Collectrice de transit", "Artère", "Nationale", "Régionale"}
)
# Not part of the drivable network at all: a ferry is not a road a van can
# plow, and routing a "walk" across the river through one is nonsense.
NOT_DRIVABLE = frozenset({"Rue piétonne", "Liaison maritime"})
CLOSED_CHARACTERISTICS = frozenset({"Chemin privé", "Projetée"})

# OSM `building` values that mean someone lives there year-round. `yes` is the
# generic value and in rural Québec is mostly houses; sheds and camps are not.
YEAR_ROUND_BUILDINGS = frozenset(
    {"yes", "house", "residential", "detached", "semidetached_house", "terrace",
     "apartments", "bungalow", "farm", "dormitory", "duplex"}
)


def classify_segment(
    gestion: str | None, road_class: str | None, characteristic: str | None
) -> WinterAccess:
    """Base class of one segment. A municipal local road starts `UNCERTAIN`: it
    is promoted to `LIKELY` by `RoadNet` only if it serves a dwelling."""
    g, c, k = (gestion or "").strip(), (road_class or "").strip(), (characteristic or "").strip()
    if g == "Privé" or k in CLOSED_CHARACTERISTICS or c in NOT_DRIVABLE:
        return WinterAccess.UNLIKELY
    if g == TQ:
        if c in PROVINCIAL_PLOWED:
            return WinterAccess.PLOWED
        if c in ("Locale", "Collectrice municipale"):
            return WinterAccess.LIKELY
        return WinterAccess.UNCERTAIN  # "Accès aux ressources", "Sans classe", …
    if g == "Municipal" and c in MUNICIPAL_ARTERIES:
        return WinterAccess.LIKELY
    return WinterAccess.UNCERTAIN  # municipal local, FORET, SÉPAQ, federal, unknown


@dataclass(frozen=True)
class RoadAccess:
    """What the nearest road offers a place, and what is left to walk."""
    winter: WinterAccess
    walk_in_m: float        # network metres from the likely end of plowing, incl. `gap_m`
    gap_m: float            # straight line from the place to the road
    road_name: str
    gestion: str
    road_class: str


class RoadNet:
    """Segments, their winter class, the plowed reach and walk-in distances.

    Segments connect only at endpoints (AQréseau splits roads at junctions).
    """

    def __init__(
        self,
        lines: Sequence[LineString],
        access: Sequence[WinterAccess],
        gestion: Sequence[str],
        road_class: Sequence[str],
        names: Sequence[str],
        dwelling_edges: Sequence[bool] | None = None,
    ) -> None:
        """`dwelling_edges[i]`: a year-round dwelling stands beside segment i.
        Municipal local roads that lead to one are promoted to LIKELY (a
        municipality plows to the last house). Pass None when `access` is
        already final, e.g. when loading a saved network."""
        self.lines = list(lines)
        self.access = list(access)
        self.gestion = list(gestion)
        self.road_class = list(road_class)
        self.names = list(names)
        self.length = np.array([max(ln.length, 0.01) for ln in self.lines])

        node_ids: dict[tuple[int, int], int] = {}

        def node(x: float, y: float) -> int:
            return node_ids.setdefault((round(x), round(y)), len(node_ids))

        ends = [(ln.coords[0], ln.coords[-1]) for ln in self.lines]
        self.a = np.array([node(*s[:2]) for s, _ in ends], dtype=np.int64)
        self.b = np.array([node(*e[:2]) for _, e in ends], dtype=np.int64)
        self.n_nodes = len(node_ids)
        self.reach = self._reach_mask()
        if dwelling_edges is not None and self._serve_dwellings(dwelling_edges):
            self.reach = self._reach_mask()
        self.node_walk = self._walk_distances()
        self._tree = shapely.STRtree(self.lines)

    def _reach_mask(self) -> npt.NDArray[np.bool_]:
        """Segments joined to the provincial network by roads >= LIKELY."""
        n = len(self.lines)
        good = [a in (WinterAccess.PLOWED, WinterAccess.LIKELY) for a in self.access]
        parent = list(range(self.n_nodes))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for i in range(n):
            if good[i]:
                parent[find(int(self.a[i]))] = find(int(self.b[i]))
        seeds = {find(int(self.a[i])) for i in range(n) if self.access[i] is WinterAccess.PLOWED}
        return np.array([good[i] and find(int(self.a[i])) in seeds for i in range(n)], dtype=bool)

    def _serve_dwellings(self, dwelling_edges: Sequence[bool]) -> bool:
        """Promote municipal local roads on the way from the reach to a dwelling.

        Shortest paths from the reach, over municipal local roads only, to each
        segment with a dwelling beside it: every segment on such a path is one a
        municipality has to plow to serve that house. Roads past the last house
        stay UNCERTAIN. Returns True if anything was promoted.
        """
        n = len(self.lines)
        local = [
            self.gestion[i] == "Municipal"
            and self.road_class[i] == "Locale"
            and self.access[i] is WinterAccess.UNCERTAIN
            for i in range(n)
        ]
        adj: dict[int, list[tuple[int, int, float]]] = {}
        for i in range(n):
            if local[i]:
                a, b, w = int(self.a[i]), int(self.b[i]), float(self.length[i])
                adj.setdefault(a, []).append((b, i, w))
                adj.setdefault(b, []).append((a, i, w))
        dist: dict[int, float] = {}
        pred: dict[int, tuple[int, int]] = {}  # node -> (previous node, edge)
        heap: list[tuple[float, int]] = []
        for i in np.flatnonzero(self.reach):
            for node in (int(self.a[i]), int(self.b[i])):
                if node not in dist:
                    dist[node] = 0.0
                    heap.append((0.0, node))
        heapq.heapify(heap)
        while heap:
            d, u = heapq.heappop(heap)
            if d > dist.get(u, np.inf):
                continue
            for v, edge, w in adj.get(u, ()):
                if d + w < dist.get(v, np.inf):
                    dist[v] = d + w
                    pred[v] = (u, edge)
                    heapq.heappush(heap, (d + w, v))

        promoted: set[int] = set()
        for i in range(n):
            if not (local[i] and dwelling_edges[i]):
                continue
            ends = [x for x in (int(self.a[i]), int(self.b[i])) if x in dist]
            if not ends:
                continue  # not connected to anything plowed
            promoted.add(i)
            node = min(ends, key=lambda x: dist[x])
            while node in pred:
                node, edge = pred[node]
                promoted.add(edge)
        for i in promoted:
            self.access[i] = WinterAccess.LIKELY
        return bool(promoted)

    def display_mask(self, max_walk_m: float = 15_000.0) -> npt.NDArray[np.bool_]:
        """Segments worth drawing to answer "how far can I get": the roads beyond
        the likely end of plowing that are connected to it (within `max_walk_m`),
        and the last plowed stretch before each of them. Not the whole network.
        """
        walk = np.minimum(self.node_walk[self.a], self.node_walk[self.b])
        beyond = (
            ~self.reach
            & np.isfinite(walk)
            & (walk <= max_walk_m)
            & np.array([a is WinterAccess.UNCERTAIN for a in self.access], dtype=bool)
        )
        frontier = set(self.a[beyond].tolist()) | set(self.b[beyond].tolist())
        touches = np.array([int(a) in frontier or int(b) in frontier for a, b in zip(self.a, self.b, strict=True)])
        return np.asarray(beyond | (self.reach & touches), dtype=bool)

    def _walk_distances(self) -> npt.NDArray[np.float64]:
        """Network distance from the reach to every node (inf if unconnected)."""
        dist = np.full(self.n_nodes, np.inf)
        adj: list[list[tuple[int, float]]] = [[] for _ in range(self.n_nodes)]
        for i in range(len(self.lines)):
            a, b, w = int(self.a[i]), int(self.b[i]), float(self.length[i])
            adj[a].append((b, w))
            adj[b].append((a, w))
        heap: list[tuple[float, int]] = []
        for i in np.flatnonzero(self.reach):
            for node in (int(self.a[i]), int(self.b[i])):
                if dist[node] > 0.0:
                    dist[node] = 0.0
                    heap.append((0.0, node))
        heapq.heapify(heap)
        while heap:
            d, u = heapq.heappop(heap)
            if d > dist[u]:
                continue
            for v, w in adj[u]:
                nd = d + w
                if nd < dist[v]:
                    dist[v] = nd
                    heapq.heappush(heap, (nd, v))
        return dist

    def locate(
        self, point: Point, max_gap_m: float = 1500.0, off_network_m: float = 150.0
    ) -> RoadAccess | None:
        """Nearest road to `point` (metric CRS). None if none within `max_gap_m`.

        Further than `off_network_m` from any AQréseau road the place is on a
        road the ministry does not know — a forest road — so it cannot be
        better than UNCERTAIN whatever the nearest known road is.
        """
        idx, dist = self._tree.query_nearest(point, max_distance=max_gap_m, return_distance=True, all_matches=False)
        if len(idx) == 0:
            return None
        i, gap = int(idx[0]), float(dist[0])
        line = self.lines[i]
        t = float(line.project(point))
        if self.reach[i]:
            along = 0.0
        else:
            along = float(min(self.node_walk[self.a[i]] + t, self.node_walk[self.b[i]] + line.length - t))
        winter = self.access[i]
        if gap > off_network_m and winter in (WinterAccess.PLOWED, WinterAccess.LIKELY):
            winter = WinterAccess.UNCERTAIN
        return RoadAccess(
            winter=winter,
            walk_in_m=gap + along,
            gap_m=gap,
            road_name=self.names[i],
            gestion=self.gestion[i],
            road_class=self.road_class[i],
        )
