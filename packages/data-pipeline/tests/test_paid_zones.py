"""The paid mask must carry the authoritative wildlife-territory extents.

Regression: PATP holds only scattered fragments of the ZEC and réserves
fauniques, so a mask built from PATP alone let candidates through that sat
inside the real Zec du Bas-Saint-Laurent. The territories come from their own
shapefile, and a declared-but-missing file must fail loudly.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest
import yaml
from shapely.geometry import Point, box, shape

from vanlife_pipeline.region import Region, load_region
from vanlife_pipeline.steps import paid_zones

ZEC_WGS = box(-29.7, 40.3, -29.5, 40.5)


def _region_with_territories(tmp_path: Path, fixture_regions_dir: Path, *, write_shp: bool) -> Region:
    regions = tmp_path / "regions"
    shutil.copytree(fixture_regions_dir, regions)
    rdir = regions / "xx-test"
    sources = yaml.safe_load((rdir / "sources.yaml").read_text())
    sources["sources"]["wildlife_territories"] = {
        "archive": "tfs", "shapefile": "t.shp", "crs": "EPSG:3857",
        "columns": {"designation": "KIND", "name": "NM"},
    }
    (rdir / "sources.yaml").write_text(yaml.safe_dump(sources))
    taxonomy = yaml.safe_load((rdir / "taxonomy.yaml").read_text())
    taxonomy["wildlife_territories"] = {
        "paid_categories": [
            {"source_field": "KIND", "values": ["ZEC"], "label_key": "zec"},
        ]
    }
    (rdir / "taxonomy.yaml").write_text(yaml.safe_dump(taxonomy))

    region = load_region("xx-test", regions_dir=regions)
    region.output_dir.mkdir(parents=True, exist_ok=True)
    region.web_data_dir.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"NOM_ZONE": [], "VOCATION": [], "geometry_json": []}).to_parquet(
        region.output_dir / "quebec_tde_refined.parquet"
    )
    if write_shp:
        shp_dir = region.raw_dir / "tfs"
        shp_dir.mkdir(parents=True, exist_ok=True)
        gpd.GeoDataFrame(
            {"KIND": ["ZEC", "Pourvoirie ignorée"], "NM": ["Zec Test", "Autre"]},
            geometry=[ZEC_WGS, box(-29.2, 40.6, -29.1, 40.7)],
            crs=4326,
        ).to_crs(3857).to_file(shp_dir / "t.shp")
    return region


def test_territory_polygons_enter_the_mask_with_their_label(tmp_path, fixture_regions_dir):
    region = _region_with_territories(tmp_path, fixture_regions_dir, write_shp=True)
    paid_zones.run(region)
    feats = json.loads((region.web_data_dir / "paid_zones.geojson").read_text())["features"]
    zec = [f for f in feats if f["properties"]["source"] == "wildlife_territories"]
    assert [f["properties"]["designation"] for f in zec] == ["zec"]  # only declared kinds
    assert zec[0]["properties"]["name"] == "Zec Test"
    assert shape(zec[0]["geometry"]).covers(Point(-29.6, 40.4))


def test_a_declared_territory_source_with_no_file_is_an_error_not_a_thinner_mask(
    tmp_path, fixture_regions_dir
):
    region = _region_with_territories(tmp_path, fixture_regions_dir, write_shp=False)
    with pytest.raises(FileNotFoundError, match="download step"):
        paid_zones.run(region)
