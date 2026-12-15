"""Pipeline CLI — `python -m vanlife_pipeline <step> --region <id>`."""
from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence

from .area import parse_near
from .region import Region, ensure_dirs, load_region
from .steps import (
    access,
    candidates,
    discovery_zones,
    download,
    osm_spots,
    paid_zones,
    plan,
    refine_lands,
    road_zones,
    ski_networks,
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
    "osm_spots": osm_spots.run,
    "tiles": tiles.run,
}

# Area-scoped steps: need --near, are not part of `all`, write per-area files.
AREA_STEPS = ("access", "ski_networks", "candidates")
# Reads the files the area steps wrote for `--name`; needs no --near.
PLAN_STEP = "plan"


def run_all(region: Region) -> None:
    for name, fn in STEPS.items():
        print(f"\n=== {name} ===")
        fn(region)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vanlife-pipeline")
    parser.add_argument(
        "step",
        choices=[*STEPS, *AREA_STEPS, PLAN_STEP, "all"],
        help="Pipeline step to run, or 'all' for the full DAG. "
        f"{', '.join(AREA_STEPS)} are area-scoped (need --near) and not part of 'all'; "
        "'plan' scores their outputs (needs --name).",
    )
    parser.add_argument("--region", required=True, help="Region id, e.g. ca-qc")
    parser.add_argument("--near", help="area steps: search centre as 'LAT,LON'")
    parser.add_argument("--radius-km", type=float, default=40.0, help="area steps: search radius")
    parser.add_argument("--name", help="area steps: output basename (default: the step name)")
    args = parser.parse_args(argv)

    region = load_region(args.region)
    ensure_dirs(region)

    if args.step == "all":
        run_all(region)
    elif args.step == PLAN_STEP:
        if not args.name:
            parser.error("plan requires --name (the one given to the area steps)")
        plan.run(region, args.name)
    elif args.step in AREA_STEPS:
        if not args.near:
            parser.error(f"{args.step} requires --near LAT,LON")
        step = {"access": access, "ski_networks": ski_networks, "candidates": candidates}[args.step]
        step.run(
            region,
            parse_near(args.near),
            radius_km=args.radius_km,
            name=args.name or args.step,
        )
    else:
        STEPS[args.step](region)
    return 0


if __name__ == "__main__":
    sys.exit(main())
