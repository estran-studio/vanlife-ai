"""Shared fixtures.

Two rules the suite enforces on itself:
  1. No test reads real regional data. Everything goes through `xx_test`,
     the synthetic region under `tests/fixtures/regions/`.
  2. No test writes outside tmp. `load_region` derives raw/output/web paths
     from the regions root, so a fixture root keeps artifacts beside itself.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.factories import build_candidate
from vanlife_pipeline.region import Region, load_region

FIXTURE_REGIONS = Path(__file__).parent / "fixtures" / "regions"
REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def fixture_regions_dir() -> Path:
    return FIXTURE_REGIONS


@pytest.fixture
def xx_test(fixture_regions_dir: Path) -> Region:
    """The synthetic region. Its bbox is [-30, 40, -29, 41]."""
    return load_region("xx-test", regions_dir=fixture_regions_dir)


@pytest.fixture
def make_candidate():
    """Fixture wrapper around `build_candidate` for example-based tests."""
    return build_candidate
