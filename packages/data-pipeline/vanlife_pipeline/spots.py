"""The candidate data contract.

Every producer (OSM disturbance mining, landcover, vision) emits `Candidate`
records; every consumer (scoring, GPX export, the web app, the eval harness)
reads them. Keeping the contract here — rather than passing GeoDataFrames
around — is what lets the invariants in `invariants.py` be checked anywhere,
and what keeps the file formats (parquet, geojson, gpx) interchangeable.

Coordinates are always EPSG:4326 (lon, lat) at this boundary. Steps that work
in a metric CRS project on the way in and out.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class Signal(str, Enum):
    """Why we think this place is campable, strongest evidence first.

    Ordering is meaningful: `Signal.rank()` feeds the score, so a mapped
    gravel pit outranks a bare-ground raster blob at equal distance.
    """
    QUARRY = "quarry"                    # landuse=quarry — pit, borrow area
    ABANDONED_RAIL = "abandoned_rail"    # railway=abandoned/disused — graded, flat
    BROWNFIELD = "brownfield"            # cleared, never rebuilt
    REST_AREA = "rest_area"              # highway=rest_area, unpaved parking
    TRACK = "track"                      # highway=track — forestry road
    LANDCOVER_BARE = "landcover_bare"    # bare-ground raster patch, unmapped
    KNOWN_SPOT = "known_spot"            # confirmed by iOverlander/OSM — ground truth

    @classmethod
    def rank(cls, signal: Signal) -> float:
        """Strength in [0,1]. Used by scoring; overridable per region later."""
        return {
            cls.KNOWN_SPOT: 1.0,
            cls.QUARRY: 0.9,
            cls.ABANDONED_RAIL: 0.8,
            cls.BROWNFIELD: 0.6,
            cls.REST_AREA: 0.6,
            cls.TRACK: 0.4,
            cls.LANDCOVER_BARE: 0.3,
        }[signal]


class Tenure(str, Enum):
    """Land-tenure risk. Deliberately a score input, not a filter — the
    hard exclusions live in `ExclusionMask` and are the only absolute bar.
    """
    CROWN = "crown"                  # public, camping broadly tolerated
    UNKNOWN = "unknown"              # no tenure data covering this point
    PRIVATE_TITLE = "private_title"  # granted/leased — approach with care

    @classmethod
    def risk(cls, tenure: Tenure) -> float:
        """0.0 = no risk, 1.0 = maximum risk."""
        return {cls.CROWN: 0.0, cls.UNKNOWN: 0.4, cls.PRIVATE_TITLE: 0.9}[tenure]


class WinterAccess(str, Enum):
    """Can a van get there in winter? An estimate from who maintains the road
    and whether people live along it — never an observation.
    """
    PLOWED = "plowed"        # provincial network: plowed
    LIKELY = "likely"        # municipal road with year-round dwellings
    UNCERTAIN = "uncertain"  # forest/resource road, or no dwellings: maybe
    UNLIKELY = "unlikely"    # private or unbuilt: assume closed

    @classmethod
    def score(cls, access: WinterAccess) -> float:
        """Confidence in [0,1] that a van reaches the road in winter."""
        return {cls.PLOWED: 1.0, cls.LIKELY: 0.8, cls.UNCERTAIN: 0.4, cls.UNLIKELY: 0.05}[access]


@dataclass(frozen=True)
class Candidate:
    """One place we might sleep. Immutable — scoring returns new records."""
    id: str
    lon: float
    lat: float
    signal: Signal
    tenure: Tenure = Tenure.UNKNOWN
    road_distance_m: float | None = None
    score: float | None = None
    region_id: str = ""
    props: dict[str, Any] = field(default_factory=dict)
    # How unobserved the place is, in [0,1], from nearby buildings (1 = alone).
    discretion: float | None = None
    # Winter reach of the nearest road, and the walk from where the plowing
    # is likely to end (network metres, including the gap to the road).
    winter: WinterAccess | None = None
    walk_in_m: float | None = None

    def to_record(self) -> dict[str, Any]:
        """JSON-safe dict — the on-disk form (`*.jsonl`, one per line)."""
        d = asdict(self)
        d["signal"] = self.signal.value
        d["tenure"] = self.tenure.value
        d["winter"] = self.winter.value if self.winter else None
        return d

    @classmethod
    def from_record(cls, rec: dict[str, Any]) -> Candidate:
        winter = rec.get("winter")
        return cls(
            **{
                **rec,
                "signal": Signal(rec["signal"]),
                "tenure": Tenure(rec["tenure"]),
                "winter": WinterAccess(winter) if winter else None,
            }
        )


@dataclass(frozen=True)
class Attractor:
    """Something you want to be near: a hike, a viewpoint, a known spot, water.

    `weight` is how much *you* care, set per trip; it is not a property of
    the place itself.
    """
    id: str
    lon: float
    lat: float
    kind: str
    weight: float = 1.0
    props: dict[str, Any] = field(default_factory=dict)

    def to_record(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_record(cls, rec: dict[str, Any]) -> Attractor:
        return cls(**rec)


def candidate_ids(candidates: Sequence[Candidate]) -> set[str]:
    return {c.id for c in candidates}
