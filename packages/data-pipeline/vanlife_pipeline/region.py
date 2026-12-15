"""Loads + validates a region descriptor (regions/<id>/*.yaml).

Pipeline steps consume a single `Region` object so they don't have to
juggle YAML structure or fall back to defaults inline.
"""
from __future__ import annotations

import copy
import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

import yaml

from .spots import Tenure

# Sensible defaults applied per pipeline step when a region's region.yaml
# omits the field. Each step is expected to read from `region.step_config(name)`
# rather than hardcoding any of these values, so future regions can override
# without touching pipeline code.
PIPELINE_DEFAULTS: dict[str, dict[str, Any]] = {
    "refine_lands": {
        "simplify_tolerance_m": 50,
        "coord_decimals": 4,
    },
    "paid_zones": {
        "simplify_tolerance_m": 100,
        "coord_decimals": 4,
    },
    "road_zones": {
        "buffer_m": 1000,
        "simplify_tolerance_m": 50,
        "coord_decimals": 4,
    },
    "discovery_zones": {},
    "candidates": {},
    "osm_spots": {},
    "download": {},
}


# Repo root inferred from this file's location: <repo>/packages/data-pipeline/vanlife_pipeline/region.py
REPO_ROOT = Path(__file__).resolve().parents[3]
REGIONS_DIR = REPO_ROOT / "regions"


def _read_yaml(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    with path.open("r") as f:
        data: dict[str, Any] | None = yaml.safe_load(f)
    return data


class SourceType(str, Enum):
    """How the downloader handles an input dataset."""
    SHAPEFILE = "shapefile"      # zip download + shp → parquet
    PBF = "pbf"                  # Geofabrik .osm.pbf extract → parquet
    ARCGIS_REST = "arcgis_rest"  # paginated ArcGIS FeatureServer query → parquet


@dataclass
class Source:
    """One input dataset. `type` decides how the downloader handles it."""
    type: str = "shapefile"
    url: str = ""
    archive: str = ""
    shapefile: str = ""
    encoding: str = "utf-8"
    crs: str = "EPSG:4326"
    columns: dict[str, str] = field(default_factory=dict)
    extras: dict[str, Any] = field(default_factory=dict)

    @property
    def shp_path(self) -> str:
        """Path to the shapefile inside <raw_dir>/<archive>/."""
        return os.path.join(self.archive, self.shapefile)

    @property
    def fallback_for(self) -> str | None:
        """If set, this source is only downloaded when its primary fails."""
        return self.extras.get("fallback_for")


@dataclass
class TaxonomyEntry:
    source_field: str
    values: list[str]
    label_key: str
    color: str | None = None
    # Name prefixes that also match (case-insensitive), for open-ended vocabularies.
    prefixes: list[str] = field(default_factory=list)

    def matches(self, value: str) -> bool:
        v = value.casefold()
        return any(v == x.casefold() for x in self.values) or any(
            v.startswith(p.casefold()) for p in self.prefixes
        )


@dataclass
class ExclusionEntry:
    """A source layer whose polygons are an absolute bar (invariant VL-4)."""
    source: str
    label_key: str
    color: str | None = None


@dataclass
class TenureLayer:
    """A source layer that assigns a tenure to the points it covers."""
    source: str
    tenure: Tenure
    label_key: str

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> TenureLayer:
        raw = row.get("tenure", Tenure.UNKNOWN.value)
        try:
            tenure = Tenure(raw)
        except ValueError as exc:
            valid = ", ".join(t.value for t in Tenure)
            raise ValueError(
                f"tenure_layers[{row.get('source')!r}].tenure={raw!r} "
                f"is not one of: {valid}"
            ) from exc
        return cls(source=row["source"], tenure=tenure, label_key=row.get("label_key", ""))


@dataclass
class Taxonomy:
    public_lands_free: list[TaxonomyEntry] = field(default_factory=list)
    public_lands_paid: list[TaxonomyEntry] = field(default_factory=list)
    protected_areas_paid: list[TaxonomyEntry] = field(default_factory=list)
    wildlife_territories_paid: list[TaxonomyEntry] = field(default_factory=list)
    # Exclusion-model regions populate these two instead of the lists above.
    hard_exclusions: list[ExclusionEntry] = field(default_factory=list)
    tenure_layers: list[TenureLayer] = field(default_factory=list)
    roads_resource_prefix: str = ""

    @classmethod
    def from_yaml(cls, data: dict[str, Any] | None) -> Taxonomy:
        if not data:
            return cls()

        def _entries(rows: list[dict[str, Any]] | None) -> list[TaxonomyEntry]:
            return [TaxonomyEntry(**r) for r in (rows or [])]

        pl = data.get("public_lands", {}) or {}
        pa = data.get("protected_areas", {}) or {}
        wt = data.get("wildlife_territories", {}) or {}
        rd = data.get("roads", {}) or {}
        return cls(
            public_lands_free=_entries(pl.get("free_categories")),
            public_lands_paid=_entries(pl.get("paid_categories")),
            protected_areas_paid=_entries(pa.get("paid_categories")),
            wildlife_territories_paid=_entries(wt.get("paid_categories")),
            hard_exclusions=[
                ExclusionEntry(**row) for row in (data.get("hard_exclusions") or [])
            ],
            tenure_layers=[
                TenureLayer.from_dict(row) for row in (data.get("tenure_layers") or [])
            ],
            roads_resource_prefix=rd.get("resource_access_prefix", ""),
        )

    def exclusion_sources(self) -> list[str]:
        """Source keys whose polygons form the hard-exclusion mask."""
        return [e.source for e in self.hard_exclusions]

    def paid_public_lands_label(self, source_field: str, value: object) -> str | None:
        """Label key of the first paid category matching `value`, else None.

        PATP names are not a closed vocabulary ("Réserve faunique de Matane",
        "Zec du Bas Saint-Laurent"), so entries may match by prefix as well as
        exactly. Every consumer of the paid mask classifies through here.
        """
        if not isinstance(value, str):
            return None
        for e in self.public_lands_paid:
            if e.source_field == source_field and e.matches(value):
                return e.label_key
        return None


class TenureModel(str, Enum):
    """How a region's land-tenure data answers "may I sleep here?".

    Québec's PATP names public land *positively*: nothing is campable unless a
    polygon says so. Newfoundland inverts it — the Crown holds ~95% of the
    province by default and the useful data is what has been carved *out* of
    it. The pipeline needs to know which way round it is; nothing else in the
    code may assume one model.
    """
    INCLUSION = "inclusion"   # campable only where a polygon grants it
    EXCLUSION = "exclusion"   # campable everywhere a polygon does not forbid it


@dataclass
class LandTenure:
    model: TenureModel = TenureModel.INCLUSION
    # Tenure assigned to a point no polygon covers. Under `exclusion` this is
    # normally CROWN; under `inclusion` it is UNKNOWN.
    default: Tenure = Tenure.UNKNOWN

    @classmethod
    def from_yaml(cls, data: dict[str, Any] | None) -> LandTenure:
        if not data:
            return cls()
        raw_model = data.get("model", TenureModel.INCLUSION.value)
        raw_default = data.get("default", Tenure.UNKNOWN.value)
        try:
            model = TenureModel(raw_model)
        except ValueError as exc:
            valid = ", ".join(m.value for m in TenureModel)
            raise ValueError(
                f"land_tenure.model={raw_model!r} is not one of: {valid}"
            ) from exc
        try:
            default = Tenure(raw_default)
        except ValueError as exc:
            valid = ", ".join(t.value for t in Tenure)
            raise ValueError(
                f"land_tenure.default={raw_default!r} is not one of: {valid}"
            ) from exc
        return cls(model=model, default=default)


@dataclass
class Region:
    """In-memory view of a region. Constructed via load_region(id)."""
    id: str
    name_fr: str
    name_en: str
    country: str
    bbox: list[float]
    center: list[float]
    default_zoom: int
    default_lang: str
    crs: dict[str, str]
    sources: dict[str, Source]
    taxonomy: Taxonomy
    land_tenure: LandTenure
    osm_bbox: list[float] | None
    camping_rules: dict[str, Any]
    pipeline: dict[str, dict[str, Any]]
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

    def step_config(self, step_name: str) -> dict[str, Any]:
        """Return merged {defaults, region overrides} for a pipeline step.
        Steps should read every tuning knob from this dict rather than
        hardcoding constants."""
        merged = copy.deepcopy(PIPELINE_DEFAULTS.get(step_name, {}))
        merged.update(self.pipeline.get(step_name, {}) or {})
        return merged


def load_region(region_id: str, regions_dir: Path | None = None) -> Region:
    """Load a region descriptor.

    `regions_dir` defaults to the repo's `regions/`. Tests point it at a
    fixture tree so the suite never depends on real regional data.
    """
    base = Path(regions_dir) if regions_dir is not None else REGIONS_DIR
    region_dir = base / region_id
    if not region_dir.exists():
        raise FileNotFoundError(f"Region not found: {region_dir}")

    region_yaml = _read_yaml(region_dir / "region.yaml") or {}
    sources_yaml = _read_yaml(region_dir / "sources.yaml") or {}
    taxonomy_yaml = _read_yaml(region_dir / "taxonomy.yaml") or {}

    sources_raw = sources_yaml.get("sources", {}) or {}
    sources: dict[str, Source] = {}
    for key, body in sources_raw.items():
        body = dict(body)
        # Stash anything not on the dataclass into `extras`.
        known = {"type", "url", "archive", "shapefile", "encoding", "crs", "columns"}
        extras = {k: body.pop(k) for k in list(body.keys()) if k not in known}
        try:
            SourceType(body.get("type", SourceType.SHAPEFILE.value))
        except ValueError as exc:
            valid = ", ".join(t.value for t in SourceType)
            raise ValueError(
                f"{region_id}/sources.yaml: source {key!r} has type "
                f"{body.get('type')!r}, not one of: {valid}"
            ) from exc
        sources[key] = Source(extras=extras, **body)

    name = region_yaml.get("name", {}) or {}
    # A fixture tree keeps its raw/output/web artifacts beside itself; the real
    # regions/ tree writes into the repo's package + web directories.
    if regions_dir is None:
        data_root = REPO_ROOT / "packages" / "data-pipeline"
        web_root = REPO_ROOT / "apps" / "web" / "static"
    else:
        data_root = base.parent
        web_root = base.parent / "web"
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
        land_tenure=LandTenure.from_yaml(region_yaml.get("land_tenure")),
        osm_bbox=sources_yaml.get("osm", {}).get("bbox"),
        camping_rules=region_yaml.get("camping_rules", {}) or {},
        pipeline=region_yaml.get("pipeline", {}) or {},
        raw_dir=data_root / "raw" / region_yaml["id"],
        output_dir=data_root / "output" / region_yaml["id"],
        web_data_dir=web_root / "data" / region_yaml["id"],
    )


def ensure_dirs(region: Region) -> None:
    """Create raw/output/web-data directories for the region if missing."""
    region.raw_dir.mkdir(parents=True, exist_ok=True)
    region.output_dir.mkdir(parents=True, exist_ok=True)
    region.web_data_dir.mkdir(parents=True, exist_ok=True)
