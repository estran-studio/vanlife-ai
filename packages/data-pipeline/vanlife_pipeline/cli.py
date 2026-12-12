"""Pipeline CLI — `python -m vanlife_pipeline <step> --region <id>`."""
from __future__ import annotations

import argparse
import sys
from collections.abc import Callable

from .region import Region, ensure_dirs, load_region
from .steps import (
    candidates,
    discovery_zones,
    download,
    osm_spots,
    paid_zones,
    refine_lands,
    road_zones,
    tiles,
)

StepFn = Callable[[Region], None]

# Order matters for `all` — each step assumes its predecessors ran.
STEPS: dict[str, StepFn] = {
    "download": download.run,
    "refine_lands": refine_lands.run,
    "road_zones": road_zones.run,
    "paid_zones": paid_zones.run,
    "discovery_zones": discovery_zones.run,
    "candidates": candidates.run,
    "osm_spots": osm_spots.run,
    "tiles": tiles.run,
}


def run_all(region: Region) -> None:
    for name, fn in STEPS.items():
        print(f"\n=== {name} ===")
        fn(region)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="vanlife-pipeline")
    parser.add_argument(
        "step",
        choices=list(STEPS.keys()) + ["all"],
        help="Pipeline step to run, or 'all' for the full DAG.",
    )
    parser.add_argument("--region", required=True, help="Region id, e.g. ca-qc")
    args = parser.parse_args(argv)

    region = load_region(args.region)
    ensure_dirs(region)

    if args.step == "all":
        run_all(region)
    else:
        STEPS[args.step](region)
    return 0


if __name__ == "__main__":
    sys.exit(main())
