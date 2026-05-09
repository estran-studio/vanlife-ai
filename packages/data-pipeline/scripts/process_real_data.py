"""Deprecated wrapper. Use `python -m vanlife_pipeline download --region <id>` instead.
Kept so anyone running the old command still gets a working pipeline."""
import sys

from vanlife_pipeline.cli import main

REGION = "ca-qc"  # historic default
sys.exit(main(["download", "--region", REGION]))
