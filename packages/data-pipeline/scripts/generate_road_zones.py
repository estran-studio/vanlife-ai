"""Deprecated wrapper. Use `python -m vanlife_pipeline road_zones --region <id>` instead."""
import sys

from vanlife_pipeline.cli import main

sys.exit(main(["road_zones", "--region", "ca-qc"]))
