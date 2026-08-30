"""Deprecated wrapper. Use `python -m vanlife_pipeline refine_lands --region <id>` instead."""
import sys

from vanlife_pipeline.cli import main

sys.exit(main(["refine_lands", "--region", "ca-qc"]))
