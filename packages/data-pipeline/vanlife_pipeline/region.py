"""Loads + validates a region descriptor (regions/<id>/*.yaml).

Pipeline steps consume a single `Region` object so they don't have to
juggle YAML structure or fall back to defaults inline.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


# Repo root inferred from this file's location: <repo>/packages/data-pipeline/vanlife_pipeline/region.py
REPO_ROOT = Path(__file__).resolve().parents[3]
REGIONS_DIR = REPO_ROOT / "regions"


def _read_yaml(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    with path.open("r") as f:
        return yaml.safe_load(f)


@dataclass
class Source:
    """One downloadable input dataset (e.g. PATP TDE shapefile)."""
    url: str
    archive: str
    shapefile: str
    encoding: str = "utf-8"
    crs: str = "EPSG:4326"
    columns: Dict[str, str] = field(default_factory=dict)
    extras: Dict[str, Any] = field(default_factory=dict)

    @property
    def shp_path(self) -> str:
        """Path to the shapefile inside <raw_dir>/<archive>/."""
        return os.path.join(self.archive, self.shapefile)


@dataclass
class TaxonomyEntry:
    source_field: str
    values: List[str]
    label_key: str
    color: Optional[str] = None


@dataclass
class Taxonomy:
    public_lands_free: List[TaxonomyEntry] = field(default_factory=list)
    public_lands_paid: List[TaxonomyEntry] = field(default_factory=list)
    protected_areas_paid: List[TaxonomyEntry] = field(default_factory=list)
    roads_resource_prefix: str = ""

    @classmethod
    def from_yaml(cls, data: Optional[Dict[str, Any]]) -> "Taxonomy":
        if not data:
            return cls()

        def _entries(rows):
            return [TaxonomyEntry(**r) for r in (rows or [])]

        pl = data.get("public_lands", {}) or {}
        pa = data.get("protected_areas", {}) or {}
        rd = data.get("roads", {}) or {}
        return cls(
            public_lands_free=_entries(pl.get("free_categories")),
            public_lands_paid=_entries(pl.get("paid_categories")),
            protected_areas_paid=_entries(pa.get("paid_categories")),
            roads_resource_prefix=rd.get("resource_access_prefix", ""),
        )

    def public_lands_paid_values(self) -> List[str]:
        """All NOM_ZONE-style values flagged as paid in PATP."""
        out: List[str] = []
        for e in self.public_lands_paid:
            out.extend(e.values)
        return out


@dataclass
class Region:
    """In-memory view of a region. Constructed via load_region(id)."""
    id: str
    name_fr: str
    name_en: str
    country: str
    bbox: List[float]
    center: List[float]
    default_zoom: int
    default_lang: str
    crs: Dict[str, str]
    sources: Dict[str, Source]
    taxonomy: Taxonomy
    osm_bbox: Optional[List[float]]
    camping_rules: Dict[str, Any]
    raw_dir: Path
    output_dir: Path
    web_data_dir: Path

    @property
    def display_crs(self) -> str:
        return self.crs.get("display", "EPSG:4326")

    @property
    def lands_crs(self) -> str:
        return self.crs.get("source_lands", "EPSG:4326")

    @property
    def roads_crs(self) -> str:
        return self.crs.get("source_roads", "EPSG:4326")

    @property
    def admin_crs(self) -> str:
        return self.crs.get("source_admin", "EPSG:4326")


def load_region(region_id: str) -> Region:
    region_dir = REGIONS_DIR / region_id
    if not region_dir.exists():
        raise FileNotFoundError(f"Region not found: {region_dir}")

    region_yaml = _read_yaml(region_dir / "region.yaml") or {}
    sources_yaml = _read_yaml(region_dir / "sources.yaml") or {}
    taxonomy_yaml = _read_yaml(region_dir / "taxonomy.yaml") or {}

    sources_raw = sources_yaml.get("sources", {}) or {}
    sources: Dict[str, Source] = {}
    for key, body in sources_raw.items():
        body = dict(body)
        # Stash anything not on the dataclass into `extras`.
        known = {"url", "archive", "shapefile", "encoding", "crs", "columns"}
        extras = {k: body.pop(k) for k in list(body.keys()) if k not in known}
        sources[key] = Source(extras=extras, **body)

    name = region_yaml.get("name", {}) or {}
    return Region(
        id=region_yaml["id"],
        name_fr=name.get("fr", region_yaml["id"]),
        name_en=name.get("en", region_yaml["id"]),
        country=region_yaml.get("country", ""),
        bbox=region_yaml.get("bbox", [-180, -90, 180, 90]),
        center=region_yaml.get("center", [0, 0]),
        default_zoom=region_yaml.get("default_zoom", 5),
        default_lang=region_yaml.get("default_lang", "en"),
        crs=region_yaml.get("crs", {}) or {},
        sources=sources,
        taxonomy=Taxonomy.from_yaml(taxonomy_yaml),
        osm_bbox=sources_yaml.get("osm", {}).get("bbox"),
        camping_rules=region_yaml.get("camping_rules", {}) or {},
        raw_dir=REPO_ROOT / "packages" / "data-pipeline" / "raw" / region_yaml["id"],
        output_dir=REPO_ROOT / "packages" / "data-pipeline" / "output" / region_yaml["id"],
        web_data_dir=REPO_ROOT / "apps" / "web" / "static" / "data" / region_yaml["id"],
    )


def ensure_dirs(region: Region) -> None:
    """Create raw/output/web-data directories for the region if missing."""
    region.raw_dir.mkdir(parents=True, exist_ok=True)
    region.output_dir.mkdir(parents=True, exist_ok=True)
    region.web_data_dir.mkdir(parents=True, exist_ok=True)
