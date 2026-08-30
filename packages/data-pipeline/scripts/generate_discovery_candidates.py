"""Deprecated wrapper. Use `python -m vanlife_pipeline candidates --region <id>` instead."""
import sys

from vanlife_pipeline.cli import main

sys.exit(main(["candidates", "--region", "ca-qc"]))
