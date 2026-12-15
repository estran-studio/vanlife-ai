# VanLife Discovery AI

A local-first, privacy-focused geographical processing layer for discovering off-grid camping spots, region by region.

## Multi-region

The app is designed to grow to cover North America and eventually the world. Every region is a self-contained unit of config + data + downloads under `regions/<id>/`. The current integration status:

| ID | Region | Status |
|---|---|---|
| `ca-qc` | Québec | ✅ ready |
| `ca-on`, `ca-bc`, `us-mt`, `us-co` | Ontario, BC, Montana, Colorado | ⏳ planned |

See [`regions/STATUS.md`](regions/STATUS.md) (auto-generated) for the full list, and [`ARCHITECTURE.md`](ARCHITECTURE.md) for how to add a new region.

## Project Structure

```
regions/                     ← per-region config (YAML/JSON), one self-contained unit each
  registry.yaml              ← single source of truth for which regions exist
  STATUS.md                  ← auto-generated human-readable status
  ca-qc/                     ← Québec: region, sources, taxonomy, layers, labels.fr/en
  ca-on/, ca-bc/, us-mt/, us-co/ ← stubs (region.yaml only, status: planned)
packages/
  data-pipeline/             ← Python pipeline (download → parquet → geojson outputs)
    vanlife_pipeline/        ← installable package; CLI: `python -m vanlife_pipeline <step> --region <id>`
    scripts/build_registry.py← regenerates apps/web/static/{regions.json,regions/<id>/*}
    scripts/*.py             ← deprecated shims kept for backwards compat
  browser-extension/         ← Chrome/Brave MV3 extension (region-neutral)
  core/                      ← Rust/WASM orchestrator (planned)
apps/
  web/                       ← SvelteKit + MapLibre + PMTiles
    src/routes/
      +page.svelte           ← region picker (world map, status dots)
      [region]/+page.svelte  ← per-region map (config-driven)
    src/lib/regions/         ← registry, i18n, map-config helpers
    static/data/<id>/        ← per-region pipeline outputs (gitignored)
docs/                        ← Technical docs, research notes
```

## Getting Started

```bash
# Install web dependencies
npm install                        # workspace root: handles apps/web + browser-extension

# Set up the data pipeline once
python3 -m venv /tmp/vanlife_pipeline_env
/tmp/vanlife_pipeline_env/bin/pip install -e packages/data-pipeline

# Run the pipeline for Québec (downloads ~300MB, takes ~10–15 min)
/tmp/vanlife_pipeline_env/bin/python -m vanlife_pipeline all --region ca-qc

# Around a point (outputs in output/<id>/, same --name for all four steps):
#   access        road winter classes (AQréseau) + OSM buildings       (slow, ~2 min, once per area)
#   candidates    quarries / abandoned rail / track entries, rated for
#                 discretion and winter access -> <name>.candidates.jsonl (~90 s)
#   ski_networks  public-land track networks + modelled snow *now*
#                 -> <name>.gpx, .attractors.jsonl      (fast; rerun after each storm)
#   plan          scores sleep spots against snowy networks -> <name>.plan.gpx (instant)
PY=/tmp/vanlife_pipeline_env/bin/python
AREA="--region ca-qc --near 48.45,-68.52 --radius-km 45 --name rimouski"
$PY -m vanlife_pipeline access       $AREA
$PY -m vanlife_pipeline candidates   $AREA
$PY -m vanlife_pipeline ski_networks $AREA
$PY -m vanlife_pipeline plan         --region ca-qc --name rimouski
# `plan` also writes apps/web/static/data/<id>/area_<name>.geojson, area_<name>_access.geojson
# and areas.json: the site lists the area under "Dormir + ski" with a roads layer.

# Refresh the public registry mirrors so the web app sees what's available
/tmp/vanlife_pipeline_env/bin/python packages/data-pipeline/scripts/build_registry.py

# Boot the web app
npm --prefix apps/web run dev      # http://localhost:5173/
```

Visit `/` for the region picker, `/ca-qc` for the Quebec map. The map view lives in the URL hash (`/ca-qc#9.50/48.85000/-67.53000` = zoom/lat/lng), so any view can be bookmarked; a plain reload returns to the last view.

## Deployment

Public site: <https://vanlife.estran.studio> (Cloudflare Pages project `vanlife-ai`).

- **App**: `.github/workflows/pages.yml` builds `apps/web` (after regenerating the region registry) and runs `wrangler pages deploy` on every push to `main` touching the web app or `regions/`.
- **Data**: pipeline outputs are not in git and exceed the Pages 25 MiB/file limit. The map layers are PMTiles archives (pipeline step `tiles`): the browser fetches only the tiles in view with HTTP Range requests. They live in the R2 bucket `vanlife-web` and are served same-origin at `/data/*` by `apps/web/functions/data/[[path]].js`. After running the pipeline, publish them with `make publish-data` (needs `wrangler login`).

## Core Principles
1. **Local-first**: every map renders client-side; no server-side storage of user data.
2. **BYOK**: Bring Your Own Key for AI inference.
3. **Geo-efficient**: the pipeline cuts map layers into PMTiles vector tiles; the browser loads only what is on screen.
4. **Region-as-config**: the legal categories, CRSs, sources, and labels for a region all live in `regions/<id>/*.yaml` — adding a new region means adding YAML + running the pipeline, not editing pipeline code.
