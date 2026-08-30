"""Deprecated wrapper. Use `python -m vanlife_pipeline osm_spots --region <id>` instead."""
import sys

from vanlife_pipeline.cli import main

sys.exit(main(["osm_spots", "--region", "ca-qc"]))
