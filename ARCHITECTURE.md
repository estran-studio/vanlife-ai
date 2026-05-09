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
- **Local Storage**: Stores encrypted API keys and vehicle profiles.

