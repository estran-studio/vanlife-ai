"""Deprecated wrapper. Use `python -m vanlife_pipeline paid_zones --region <id>` instead."""
import sys

from vanlife_pipeline.cli import main

sys.exit(main(["paid_zones", "--region", "ca-qc"]))
