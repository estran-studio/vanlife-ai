"""Tiles: the PMTiles archives are what the map reads — layer names, property
names and lon/lat placement are the contract with regions/<id>/layers.yaml."""
from __future__ import annotations

import json
import shutil

import geopandas as gpd
import pandas as pd
import pyogrio
import pytest
import shapely
from shapely.geometry import LineString, box

from vanlife_pipeline.region import load_region
from vanlife_pipeline.steps import tiles


def test_tiles_keep_layer_names_properties_and_placement(tmp_path, fixture_regions_dir):
    regions = tmp_path / "regions"
    shutil.copytree(fixture_regions_dir, regions)
    region = load_region("xx-test", regions_dir=regions)
    region.output_dir.mkdir(parents=True, exist_ok=True)
    region.web_data_dir.mkdir(parents=True, exist_ok=True)

    def geojson(geom):
        return json.dumps(shapely.geometry.mapping(geom))

    pd.DataFrame(
        {
            "NOM_ZONE": ["Zec du Test"],
            "VOCATION": ["Utilisation multiple"],
            "geometry_json": [geojson(box(-29.8, 40.2, -29.6, 40.4))],
        }
    ).to_parquet(region.output_dir / "quebec_tde_refined.parquet")
    pd.DataFrame(
        {
            "highway": ["track", "track"],
            "geometry_json": [geojson(LineString([(-29.9, 40.5), (-29.7, 40.5)])), None],
        }
    ).to_parquet(region.output_dir / "discovery_zones.parquet")
    gpd.GeoDataFrame(
        {"name": ["Parc"], "source": ["test"], "designation": ["parc"]},
        geometry=[box(-29.4, 40.6, -29.2, 40.8)],
        crs=4326,
    ).to_file(region.web_data_dir / "paid_zones.geojson", driver="GeoJSON")

    tiles.run(region)
    tiles.run(region)  # rerunning the step replaces the archives

    def read(name):
        """Features come back once per max-zoom tile they cross."""
        path = region.web_data_dir / f"{name}.pmtiles"
        assert pyogrio.list_layers(path)[0][0] == name
        return pyogrio.read_dataframe(path).to_crs(4326)

    lands = read("lands")
    assert set(lands["zone"]) == {"Zec du Test"}
    assert set(lands["vocation"]) == {"Utilisation multiple"}
    assert lands.total_bounds == pytest.approx([-29.8, 40.2, -29.6, 40.4], abs=1e-3)

    roads = read("roads")
    assert roads.total_bounds == pytest.approx([-29.9, 40.5, -29.7, 40.5], abs=1e-3)

    paid = read("paid_zones")
    assert set(paid["designation"]) == {"parc"}
    assert paid.total_bounds == pytest.approx([-29.4, 40.6, -29.2, 40.8], abs=1e-3)
