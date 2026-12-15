"""The OSM-extract roads reader: class filter, bbox clip, and the two-CRS
parquet contract downstream steps rely on (`geom` metric, `geometry_json` WGS84)."""
from __future__ import annotations

import json
from pathlib import Path

import shapely

from vanlife_pipeline.steps.download import _read_pbf_roads

TINY = Path(__file__).parent / "fixtures" / "osm" / "tiny.osm"
BBOX = (-68.0, 48.0, -67.0, 49.0)


def _rows(**kw):
    args = {"highway_types": ["track", "unclassified"], "bbox": BBOX, "target_crs": "EPSG:3798"}
    args.update(kw)
    return _read_pbf_roads(str(TINY), **args).to_pylist()


def test_keeps_only_requested_classes_inside_bbox():
    rows = _rows()
    assert {r["osm_id"] for r in rows} == {100, 101}  # 102 footway, 103 outside bbox
    assert {r["highway"] for r in rows} == {"track", "unclassified"}


def test_class_filter_is_honoured():
    assert {r["osm_id"] for r in _rows(highway_types=["track"])} == {100}


def test_geom_is_metric_and_geometry_json_is_wgs84():
    row = next(r for r in _rows() if r["osm_id"] == 100)
    assert row["name"] == "Chemin du Lac"
    lon, lat = json.loads(row["geometry_json"])["coordinates"][0]
    assert (lon, lat) == (-67.5, 48.5)
    x, y = shapely.from_wkb(row["geom"]).coords[0]
    assert abs(x) > 1000 and abs(y) > 1000  # metres, not degrees
