"""Deprecated wrapper. Use `python -m vanlife_pipeline discovery_zones --region <id>` instead."""
import sys

from vanlife_pipeline.cli import main

sys.exit(main(["discovery_zones", "--region", "ca-qc"]))
