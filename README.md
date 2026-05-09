# VanLife Discovery AI

A local-first, privacy-focused geographical processing layer for discovering off-grid camping spots.

## Project Structure
- `apps/web`: SvelteKit frontend with MapLibre.
- `packages/core`: Rust-based orchestrator (compiled to WASM).
- `packages/data-pipeline`: Scripts for converting government data (SHP/GeoJSON) to GeoParquet.
- `packages/browser-extension`: Chrome/Brave extension that captures AllTrails and iOverlander data as the user browses. See [`CHROME_SCRAPER.md`](packages/browser-extension/CHROME_SCRAPER.md).
- `docs/`: Technical documentation and research.

## Getting Started
(Detailed setup instructions for Rust/WASM and SvelteKit will be added as we implement the MVP).

## Core Principles
1. **Stateless**: No server-side storage for user data or spots.
2. **BYOK**: Bring Your Own Key for AI inference.
3. **Geo-Efficient**: Spatial queries powered by DuckDB-Wasm and GeoParquet.

