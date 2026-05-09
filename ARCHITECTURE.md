# Architecture - VanLife Discovery AI

## System Overview
The application operates as a client-side orchestrator. It fetches spatial data, processes it locally, and selectively sends "high-potential" candidates to Vision Language Models (VLM).

## Data Flow
1. **Ingestion**: User loads GeoParquet files (e.g., Quebec Public Lands) and local GPX/KML files.
2. **Spatial Indexing**: Data is indexed using H3 or S2 cells to create a queryable heatmap.
3. **Cascade Filtering**:
    - **Tier 1 (Heuristic)**: DuckDB queries filter by land type and proximity to water/roads.
    - **Tier 2 (Vision-Lite)**: OpenCV/NDVI analysis on satellite tiles (if available) to detect vegetation vs. clearing.
    - **Tier 3 (VLM)**: GPT-4o/Gemini-Pro-Vision evaluates the best candidates for site flat-ness, accessibility, and Starlink visibility.
4. **Output**: A "Discovery Manifest" (JSON/GPX) is generated for navigation.

## Core Components

### 1. Geo-Orchestrator (Rust/WASM)
- Manages the lifecycle of discovery tasks.
- Interfaces with DuckDB-Wasm for spatial queries.
- Dispatches tasks to specific Adapters.

### 2. Adapters (Providers)
- **Geo-Legal**: Logic for ZECs, Public Lands, and Restricted areas (Quebec-first).
- **Vision**: Interfaces with satellite imagery providers and VLM APIs.
- **AttractionSource**: Ingests POIs from GPX/KML to weight spot scores. Accepts the normalized JSON produced by the browser extension or the developer scraper scripts.

### 3. Data Ingestion — Browser Extension

A Chrome/Brave extension (`packages/browser-extension/`) captures spot data client-side as the user browses AllTrails or iOverlander. No server or credentials required — the extension intercepts the sites' own API calls.

- **iOverlander**: intercepts `GET /api/maps/places.json` (fires on map pan/zoom).
- **AllTrails**: intercepts `POST /api/alltrails/explore/v1/search` (fires on explore map pan/zoom) and extracts `__NEXT_DATA__` on individual trail pages.
- **Output**: a normalized `vanlife_export_*.json` ready for pipeline ingestion.

For bulk/developer use, Playwright scripts in `packages/browser-extension/scripts/` can scrape a full region programmatically by connecting to a running Brave instance via CDP.

See [`packages/browser-extension/CHROME_SCRAPER.md`](packages/browser-extension/CHROME_SCRAPER.md) for full technical details.

### 3. Frontend (SvelteKit)
- **Map View**: MapLibre GL JS for real-time heatmap rendering.
- **Control Panel**: Task management, API key configuration, and vehicle profile settings.
- **Human-in-the-Loop**: UI for manual spot validation and prompt adjustment.

## Local-First Persistence
- **IndexedDB**: Used for caching MapLibre vector tiles and GeoParquet chunks.
- **Local Storage**: Stores encrypted API keys, vehicle profiles, and the chosen UI language per region.

## Multi-region architecture

Every region is a self-contained unit under `regions/<id>/` (ISO-like ids: `ca-qc`, `us-mt`, etc.). The structure is:

```
regions/<id>/
  region.yaml      — id, names, country, bbox, center, default_zoom, CRSs, default_lang, camping_rules
  sources.yaml     — download URLs, archive names, shapefile paths, encoding, column mappings
  taxonomy.yaml    — legal categories → standardized {free, paid} classification with stable label_keys
  layers.yaml      — basemap + WMS endpoints + vector data layers + exclusion overlay
  labels.fr.json   — UI strings (French)
  labels.en.json   — UI strings (English)
```

Plus a single `regions/registry.yaml` that lists every region and its integration status (`ready`, `partial`, `planned`). A small build step (`packages/data-pipeline/scripts/build_registry.py`) generates the public mirrors consumed by the web app:

```
apps/web/static/regions.json          — registry (status table)
apps/web/static/regions/<id>/*.json   — per-region region.json, layers.json, taxonomy.json, labels.{fr,en}.json
apps/web/static/data/<id>/            — per-region pipeline outputs (parquets, GeoJSONs)
```

### Pipeline invocation

```
python -m vanlife_pipeline <step> --region <id>
# steps: download | refine_lands | road_zones | paid_zones | discovery_zones | candidates | osm_spots | all
```

Each step is `vanlife_pipeline.steps.<step>.run(region: Region)` consuming the YAML; no Python code is region-specific.

### How to add a new region

1. Add an entry to `regions/registry.yaml` with `status: planned`.
2. Create `regions/<id>/region.yaml` (id, name, bbox, center, zoom, lang).
3. When you have the data:
   - Fill `sources.yaml` (URLs, shapefile filenames, columns, encoding).
   - Fill `taxonomy.yaml` mapping legal categories to `paid` / `free`. Reuse stable `label_key`s; only add new keys when the region introduces a category not already present (e.g. US-style "BLM land").
   - Fill `layers.yaml` with the WMS endpoints + vector layer ids you want on the map.
   - Add `labels.fr.json` and `labels.en.json` (or just one — fallback is FR).
4. `python -m vanlife_pipeline all --region <id>` to build the data files.
5. `python packages/data-pipeline/scripts/build_registry.py` to regenerate the public mirrors.
6. Flip the registry status to `partial` (some layers ok) or `ready` (everything ok).

The web app picks up the new region automatically on next page load — no Svelte code change required.

