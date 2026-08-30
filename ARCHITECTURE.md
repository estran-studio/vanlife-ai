# Architecture - VanLife Discovery AI

> **⚠ Partly superseded — 2026-08-29.** Three parts of this document describe a
> design that was abandoned: the client-side orchestrator (§System Overview,
> §Core Components 1), the browser-side VLM cascade (§Data Flow tier 2–3), and
> the tenure-first detection model. See `docs/DECISIONS.md` D-002 and D-003.
>
> Still accurate: the multi-region architecture, the pipeline invocation, and
> the browser-extension ingestion. This file gets rewritten when the tier-1
> detector lands — not before, because rewriting docs ahead of code is how the
> previous design became fiction.

## System Overview
The application operates as a client-side orchestrator. It fetches spatial data, processes it locally, and selectively sends "high-potential" candidates to Vision Language Models (VLM). A core architectural requirement is **Resumability**: long-running tasks (H3 indexing, Vision analysis) must be chunked and persisted to survive tab closures or app restarts.

## Data Flow
1. **Ingestion**: User loads GeoParquet files (e.g., Quebec Public Lands) and local GPX/KML files.
2. **Road-Crawler Initialization**: Instead of random sampling, the Geo-Orchestrator employs a **Road-Crawler** algorithm. It segments the road network (from the `roads` parquet) into 50m-100m intervals.
3. **Spatial Indexing**: Roads and surrounding land data are indexed using H3 cells to focus analysis only on the "Road Corridor."
4. **Cascade Filtering (Atomic Execution)**:
    - **Tier 1 (Heuristic - Road Traversal)**: 
        - DuckDB-Wasm "walks" the road network.
        - **Signature Detection**: It looks for geometric anomalies:
            - **Widenings**: Sudden increases in the road shoulder width.
            - **Spurs**: Very short road segments (dead ends) branching off the main logging road.
            - **Clearings**: Proximity to known open areas from government land-use data.
    - **Tier 2 (Vision-Lite - Local WASM)**:
        - **Targeted Fetch**: Satellite tiles are fetched only for the "anomalies" found in Tier 1.
        - **Analyze**: Rust-based analysis (NDVI/RGB) confirms if the "widening" is actually a clear, flat surface or just dense brush.
        - **Filter**: Candidates with high clearing scores (>0.7) are promoted.
    - **Tier 3 (VLM - Remote AI)**:
        - **Targeted Inference**: Selected tiles are sent to GPT-4o or Gemini-Pro-Vision.
        - **Few-Shot Prompting**: VLM calls may include reference images of confirmed local spots to improve context.
        - **Contextual Query**: Prompt asks about flatness, accessibility, and potential obstructions.
        - **Validation**: High-confidence spots are added to the Discovery Manifest.
5. **Persistence**: Every chunk completion (including tile thumbnails and VLM responses) is saved to IndexedDB.
6. **Output**: A "Discovery Manifest" (JSON/GPX) is generated for navigation.

## Core Components

### 1. Geo-Orchestrator (Rust/WASM)
- **Portability**: Designed as a pure Rust core to ensure future portability between WASM (Browser) and Native (Tauri/CLI).
- **Task Manager**: Manages a queue of atomic chunks.
- **State Machine**: Tracks the status of every chunk (Pending, Processing, Completed, Failed).
- **Interfaces**:
    - **DuckDB-Wasm**: For spatial queries.
    - **IndexedDB**: Via `rexie` or similar, for persistent state storage.
    - **VLM Adapters**: For AI inference.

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

### 4. Similarity Guidance (Ground Truth)
The engine uses confirmed spots from iOverlander and OSM to refine discovery:
- **Campsite Signatures**: Tier 2 heuristics are tuned based on the NDVI/RGB profiles of confirmed local spots.
- **Few-Shot Context**: Tier 3 VLM calls use "Positive" reference tiles to help the AI understand local terrain.
- **Negative Avoidance**: Uses "Prohibited" spots to help the engine ignore similar-looking restricted areas.

### 5. Frontend (SvelteKit)
- **Map View**: MapLibre GL JS for real-time heatmap rendering.
- **Control Panel**: Task management, API key configuration, and vehicle profile settings.
- **Human-in-the-Loop**: UI for manual spot validation and prompt adjustment.

## Local-First Persistence
- **IndexedDB**:
    - **Tile Cache**: Caching MapLibre vector tiles and GeoParquet chunks for offline use.
    - **Task Queue**: Stores the state of active and historical discovery tasks.
    - **Chunk Store**: Persists atomic units of work (e.g., specific H3 cell analysis) to enable resumable processing across sessions.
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

