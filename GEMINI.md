# GEMINI.md - VanLife Discovery AI

## Project Vision
VanLife Discovery AI is a high-performance, local-first "Geographical Processing Layer". It discovers and validates off-grid camping spots by crossing weak signals using AI inference, without maintaining a central database.

## Core Mandates
- **Local-First & Stateless**: No central database for spots. All logic runs in the user's browser via WebAssembly (Rust) and DuckDB-Wasm.
- **Resumable & Portable**: Long-running discovery tasks must be chunked and persisted in IndexedDB to survive tab closures. The core logic (Geo-Orchestrator) must be written in pure Rust for portability (WASM/Native).
- **Privacy & BYOK**: "Bring Your Own Key" for all AI inference. Support for OpenAI-compatible APIs (OpenRouter, Ollama, etc.).
- **Performance**: Use GeoParquet for spatial data and H3 indexing for heatmap generation.
- **Surgical Execution**: Every feature must be validated against its technical feasibility in a browser environment.

## Tech Stack
- **Frontend**: Svelte (Kit) + MapLibre GL JS.
- **Core Engine**: Rust compiled to WebAssembly (WASM).
- **Data Layer**: DuckDB-Wasm + GeoParquet.
- **Inference**: OpenAI-compatible client (supporting local and cloud providers).

## Development Standards
- **Naming**: Use `PascalCase` for Svelte components, `snake_case` for Rust functions/variables, and `camelCase` for TypeScript.
- **Architecture**: Modular "Adapter" pattern for Geo-Legal and Vision providers.
- **Testing**: Prioritize integration tests for the WASM bridge and DuckDB queries.
- **Documentation**: All core logic must be documented in `ARCHITECTURE.md`.

## Project Constraints
- **Geography First**: Initial implementation focused on Quebec (Public Lands / ZECs).
- **Cost Efficiency**: Minimize VLM calls by using heuristic filters (NDVI, OpenCV) before AI analysis.

