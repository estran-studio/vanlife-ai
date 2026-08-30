"""Region loading — the config contract every step depends on."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from vanlife_pipeline.region import PIPELINE_DEFAULTS, load_region

REPO_ROOT = Path(__file__).resolve().parents[3]
REGIONS_DIR = REPO_ROOT / "regions"


def test_loads_names_bbox_and_crs(xx_test):
    assert xx_test.id == "xx-test"
    assert xx_test.name_fr == "Région de test"
    assert xx_test.bbox == [-30.0, 40.0, -29.0, 41.0]
    assert xx_test.lands_crs == "EPSG:3857"
    assert xx_test.display_crs == "EPSG:4326"


def test_step_config_merges_region_over_defaults(xx_test):
    cfg = xx_test.step_config("road_zones")
    assert cfg["buffer_m"] == 250, "region.yaml must win over PIPELINE_DEFAULTS"
    assert cfg["simplify_tolerance_m"] == PIPELINE_DEFAULTS["road_zones"]["simplify_tolerance_m"], (
        "an unset field must fall back to the default"
    )


def test_step_config_is_a_copy(xx_test):
    """Mutating one step's config must not poison PIPELINE_DEFAULTS."""
    before = PIPELINE_DEFAULTS["road_zones"]["buffer_m"]
    xx_test.step_config("road_zones")["buffer_m"] = 999_999
    assert PIPELINE_DEFAULTS["road_zones"]["buffer_m"] == before


def test_unknown_source_keys_land_in_extras(xx_test):
    """New source options must not require a dataclass change (region-as-config)."""
    assert xx_test.sources["roads_osm"].extras["highway_types"] == ["track", "unclassified"]
    assert xx_test.sources["public_lands"].encoding == "latin-1"


def test_taxonomy_paid_values_flatten(xx_test):
    assert xx_test.taxonomy.public_lands_paid_values() == ["PARK"]
    assert xx_test.taxonomy.roads_resource_prefix == "Resource"


def test_fixture_region_writes_beside_its_fixture_tree(xx_test, fixture_regions_dir):
    """A test must never be able to write into the real output/ or web tree."""
    for path in (xx_test.raw_dir, xx_test.output_dir, xx_test.web_data_dir):
        assert fixture_regions_dir.parent in path.parents, path


def test_missing_region_raises(fixture_regions_dir):
    with pytest.raises(FileNotFoundError):
        load_region("zz-nope", regions_dir=fixture_regions_dir)


# --- The real regions tree -------------------------------------------------

def _registry_ids() -> list[str]:
    data = yaml.safe_load((REGIONS_DIR / "registry.yaml").read_text())
    return [r["id"] for r in data["regions"]]


@pytest.mark.parametrize("region_id", _registry_ids())
def test_every_registered_region_loads(region_id):
    """Config-only check — no data files touched. A malformed region.yaml
    fails here rather than 10 minutes into a pipeline run."""
    region = load_region(region_id)
    assert region.id == region_id
    assert len(region.bbox) == 4, "bbox must be [west, south, east, north]"
    west, south, east, north = region.bbox
    assert west < east and south < north, "degenerate bbox"


def test_fixture_region_is_not_in_the_registry():
    assert "xx-test" not in _registry_ids(), "the synthetic region must never ship"
