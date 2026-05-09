"""Step: per-segment bivouac candidates from resource roads.

Carried over from packages/data-pipeline/scripts/generate_discovery_candidates.py
but currently NOT consumed by the web app — kept for a future tier-1 candidate
list. Treated as best-effort: prints a notice and exits cleanly if the
upstream parquet is missing or empty.
"""
from __future__ import annotations

from ..region import Region


def run(region: Region) -> None:
    discovery_parquet = region.output_dir / "discovery_zones.parquet"
    if not discovery_parquet.exists():
        print(f"  skip — {discovery_parquet} missing")
        return
    print(f"  candidates step is a no-op for now (upstream {discovery_parquet} present, "
          "but the web app does not yet consume discovery_candidates.parquet)")
