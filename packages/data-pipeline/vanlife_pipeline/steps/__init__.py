"""Pipeline steps. Each module exposes `run(region)` consuming a Region."""
from . import (  # noqa: F401
    candidates,
    discovery_zones,
    download,
    osm_spots,
    paid_zones,
    refine_lands,
    road_zones,
)
