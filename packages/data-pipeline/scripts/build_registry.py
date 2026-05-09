"""Generate apps/web/static/regions.json + regions/STATUS.md from regions/registry.yaml.

Run after editing regions/registry.yaml to refresh the public mirrors.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
REGISTRY_YAML = REPO_ROOT / "regions" / "registry.yaml"
REGIONS_DIR = REPO_ROOT / "regions"
WEB_REGIONS_JSON = REPO_ROOT / "apps" / "web" / "static" / "regions.json"
WEB_REGIONS_DIR = REPO_ROOT / "apps" / "web" / "static" / "regions"
STATUS_MD = REPO_ROOT / "regions" / "STATUS.md"

STATUS_EMOJI = {"ready": "✅", "partial": "🟡", "planned": "⏳"}


def _read_region(region_id: str) -> dict:
    """Pull the few fields we expose to the web app from regions/<id>/region.yaml."""
    region_yaml_path = REGIONS_DIR / region_id / "region.yaml"
    if not region_yaml_path.exists():
        return {}
    with region_yaml_path.open("r") as f:
        data = yaml.safe_load(f) or {}
    return {
        "bbox": data.get("bbox"),
        "center": data.get("center"),
        "default_zoom": data.get("default_zoom"),
        "default_lang": data.get("default_lang"),
        "camping_rules": data.get("camping_rules"),
    }


def main() -> int:
    if not REGISTRY_YAML.exists():
        print(f"Missing {REGISTRY_YAML}", file=sys.stderr)
        return 1
    with REGISTRY_YAML.open("r") as f:
        registry = yaml.safe_load(f) or {}

    regions = registry.get("regions", []) or []
    enriched = []
    for r in regions:
        rid = r.get("id")
        merged = {**r, **_read_region(rid)}
        enriched.append(merged)

    # JSON for the web app.
    WEB_REGIONS_JSON.parent.mkdir(parents=True, exist_ok=True)
    with WEB_REGIONS_JSON.open("w") as f:
        json.dump({"regions": enriched}, f, indent=2, ensure_ascii=False)
    print(f"Wrote {WEB_REGIONS_JSON} ({len(enriched)} regions)")

    # For each region, mirror layers.yaml -> static/regions/<id>/layers.json,
    # and copy labels.{fr,en}.json verbatim. The web app fetches these at runtime.
    for r in enriched:
        rid = r["id"]
        src_dir = REGIONS_DIR / rid
        out_dir = WEB_REGIONS_DIR / rid
        out_dir.mkdir(parents=True, exist_ok=True)

        # layers.yaml -> layers.json
        layers_yaml = src_dir / "layers.yaml"
        if layers_yaml.exists():
            with layers_yaml.open("r") as f:
                layers = yaml.safe_load(f) or {}
            with (out_dir / "layers.json").open("w") as f:
                json.dump(layers, f, ensure_ascii=False)

        # labels.*.json copied as-is
        for lang in ("fr", "en"):
            src = src_dir / f"labels.{lang}.json"
            if src.exists():
                (out_dir / f"labels.{lang}.json").write_text(src.read_text())

        # region.yaml core fields go into a small region.json (avoids leaking the
        # full YAML structure to the client and decouples public schema from
        # the source representation).
        region_yaml_path = src_dir / "region.yaml"
        if region_yaml_path.exists():
            with region_yaml_path.open("r") as f:
                rdata = yaml.safe_load(f) or {}
            public = {
                "id": rdata.get("id"),
                "name": rdata.get("name"),
                "country": rdata.get("country"),
                "bbox": rdata.get("bbox"),
                "center": rdata.get("center"),
                "default_zoom": rdata.get("default_zoom"),
                "default_lang": rdata.get("default_lang"),
                "camping_rules": rdata.get("camping_rules"),
                "attribution": rdata.get("attribution"),
            }
            with (out_dir / "region.json").open("w") as f:
                json.dump(public, f, ensure_ascii=False)

        # Also export taxonomy.yaml — needed at runtime so the map can build
        # the runtime color expression for tde-zec from taxonomy.public_lands.paid_categories.
        taxonomy_yaml = src_dir / "taxonomy.yaml"
        if taxonomy_yaml.exists():
            with taxonomy_yaml.open("r") as f:
                tx = yaml.safe_load(f) or {}
            with (out_dir / "taxonomy.json").open("w") as f:
                json.dump(tx, f, ensure_ascii=False)
        print(f"  Mirrored config for {rid} → {out_dir}")

    # Human-readable status.
    by_status: dict[str, list[dict]] = {"ready": [], "partial": [], "planned": []}
    for r in enriched:
        by_status.setdefault(r.get("status", "planned"), []).append(r)

    lines = [
        "# Region integration status",
        "",
        "_Auto-generated from `regions/registry.yaml` by `scripts/build_registry.py`._",
        "",
        f"**Total: {len(enriched)} regions** "
        f"— {len(by_status['ready'])} ready, "
        f"{len(by_status['partial'])} partial, "
        f"{len(by_status['planned'])} planned.",
        "",
        "| | id | name | country | status |",
        "|---|---|---|---|---|",
    ]
    for r in enriched:
        emoji = STATUS_EMOJI.get(r.get("status", "planned"), "?")
        name = r.get("name", {})
        if isinstance(name, dict):
            name_str = f'{name.get("fr", "")} / {name.get("en", "")}'
        else:
            name_str = str(name)
        lines.append(
            f"| {emoji} | `{r['id']}` | {name_str} | {r.get('country', '')} | {r.get('status', '')} |"
        )
    lines.append("")
    lines.append("## Adding a new region")
    lines.append("")
    lines.append("1. Add an entry to `regions/registry.yaml` with `status: planned`.")
    lines.append("2. Create `regions/<id>/region.yaml` (bbox, center, zoom, lang).")
    lines.append("3. When ready, mirror the structure of `regions/ca-qc/`:")
    lines.append("   `sources.yaml`, `taxonomy.yaml`, `layers.yaml`, `labels.{fr,en}.json`.")
    lines.append("4. `python -m vanlife_pipeline all --region <id>`.")
    lines.append("5. Flip the registry status to `partial` or `ready`.")
    lines.append("6. `python packages/data-pipeline/scripts/build_registry.py` to regenerate the public mirrors.")
    lines.append("")

    STATUS_MD.write_text("\n".join(lines))
    print(f"Wrote {STATUS_MD}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
