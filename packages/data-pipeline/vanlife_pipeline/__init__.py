"""Multi-region pipeline for VanLife AI.

Steps consume a `Region` descriptor (loaded from regions/<id>/*.yaml) and
write outputs to apps/web/static/data/<id>/. Driven from the CLI:
    python -m vanlife_pipeline <step> --region ca-qc
"""

from .region import Region, load_region  # noqa: F401

__all__ = ["Region", "load_region"]
