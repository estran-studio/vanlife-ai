"""Region loading — the config contract every step depends on."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from vanlife_pipeline.region import (
    PIPELINE_DEFAULTS,
    LandTenure,
    SourceType,
    TenureLayer,
    TenureModel,
    load_region,
)
from vanlife_pipeline.spots import Tenure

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


# --- Land tenure model (D-005) --------------------------------------------

def test_tenure_defaults_to_inclusion_when_unspecified(xx_test):
    """A region.yaml with no land_tenure block keeps the Québec behaviour."""
    assert xx_test.land_tenure.model is TenureModel.INCLUSION
    assert xx_test.land_tenure.default is Tenure.UNKNOWN


@pytest.mark.parametrize(
    "region_id,model,default",
    [
        ("ca-qc", TenureModel.INCLUSION, Tenure.UNKNOWN),
        ("ca-nl", TenureModel.EXCLUSION, Tenure.CROWN),
    ],
)
def test_real_regions_declare_their_tenure_model(region_id, model, default):
    """Newfoundland inverts Québec — the pipeline must be told which way."""
    region = load_region(region_id)
    assert region.land_tenure.model is model
    assert region.land_tenure.default is default


def test_unknown_tenure_model_is_rejected_with_the_valid_values():
    with pytest.raises(ValueError, match="inclusion, exclusion"):
        LandTenure.from_yaml({"model": "whatever"})


def test_unknown_default_tenure_is_rejected():
    with pytest.raises(ValueError, match="crown, unknown, private_title"):
        LandTenure.from_yaml({"model": "exclusion", "default": "freehold"})


# --- Exclusion taxonomy ----------------------------------------------------

def test_ca_nl_declares_its_hard_exclusions():
    taxonomy = load_region("ca-nl").taxonomy
    assert taxonomy.exclusion_sources() == [
        "parks",
        "natural_areas",
        "federal_lands",
        "indigenous_areas",
    ]


def test_ca_nl_maps_granted_title_to_a_tenure_not_an_exclusion():
    """Private title lowers the score; it never removes the candidate (D-003)."""
    taxonomy = load_region("ca-nl").taxonomy
    assert [t.tenure for t in taxonomy.tenure_layers] == [
        Tenure.PRIVATE_TITLE,
        Tenure.PRIVATE_TITLE,
    ]
    assert "crown_titles" not in taxonomy.exclusion_sources()


def test_unknown_tenure_in_a_tenure_layer_is_rejected():
    with pytest.raises(ValueError, match="tenure_layers"):
        TenureLayer.from_dict({"source": "x", "tenure": "leasehold"})


@pytest.mark.parametrize("region_id", _registry_ids())
def test_exclusion_regions_declare_at_least_one_hard_exclusion(region_id):
    """An exclusion-model region with no bars would pass everything — the
    single most dangerous config this schema allows."""
    region = load_region(region_id)
    if region.land_tenure.model is TenureModel.EXCLUSION:
        assert region.taxonomy.hard_exclusions, (
            f"{region_id} is exclusion-model but declares no hard_exclusions"
        )


# --- Source type contract --------------------------------------------------

@pytest.mark.parametrize("region_id", _registry_ids())
def test_every_declared_source_type_is_known(region_id):
    """Validated at load: an unknown type used to fall through to the shapefile
    downloader, where a .osm.pbf got handed to a zip extractor."""
    for name, source in load_region(region_id).sources.items():
        assert source.type in {t.value for t in SourceType}, f"{region_id}/{name}"


def test_unknown_source_type_is_rejected_at_load(tmp_path):
    region_dir = tmp_path / "xx-bad"
    region_dir.mkdir()
    (region_dir / "region.yaml").write_text("id: xx-bad\nbbox: [0, 0, 1, 1]\n")
    (region_dir / "sources.yaml").write_text(
        "sources:\n  roads:\n    type: carrier-pigeon\n    url: http://x.invalid\n"
    )
    with pytest.raises(ValueError, match="carrier-pigeon"):
        load_region("xx-bad", regions_dir=tmp_path)


# --- Camping rules honesty -------------------------------------------------

@pytest.mark.parametrize("region_id", _registry_ids())
def test_unverified_camping_rules_state_no_limit(region_id):
    """If the stay limit has not been read in the regulation, the region must
    not carry a number — a wrong legal figure is worse than none."""
    rules = load_region(region_id).camping_rules
    if rules.get("verified") is False:
        assert rules.get("free_max_days") is None, (
            f"{region_id} claims a stay limit it has not verified"
        )
