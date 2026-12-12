# Decisions

Settled questions. Each entry records what was decided, when, and **why** —
so a later session extends the reasoning instead of re-running the argument.

Re-open an entry only with new evidence. "It feels wrong" is not new evidence.

---

## D-001 — The product is a data source, not an app
**2026-08-28**

Positioning: a derived layer that is good exactly where crowdsourced apps are
blank. iOverlander and Park4Night are dense where people go and empty where
they do not — which is where the need actually bites.

**Why:** the project stalled twice on "is this a data source or a tool?". The
question is a false dichotomy that made every frontend feature defensible.
Naming the output as the product settles it: the UI is delivery, and the
delivery that matters is a GPX consumed offline.

---

## D-002 — The brain moves out of the browser
**2026-08-28**

Scoring runs as a batch pipeline producing static files. The web app renders
them. The principle kept is *usable offline*; the principle dropped is
*computed in the browser*.

**Why:** `ARCHITECTURE.md` specified a client-side orchestrator — WASM core,
resumable IndexedDB chunks, client-side VLM cascade. That made every feature a
distributed-systems problem in a tab, which is why `packages/core` was never
written and `candidates.py` is a no-op. The data is public geodata; local-first
bought privacy nobody needed at a cost that stopped the project.

**Consequence:** Tauri and a Rust core are deferred, not rejected. The
deployment abstraction that matters is the **file contract** (`spots.py`), not
an app shell — it already lets a static site, a CLI, OsmAnd and a future Tauri
app read the same output.

---

## D-003 — Detection pivots from legal tenure to physical abandonment
**2026-08-29**

What is actually useful on the ground: gravel pits, abandoned rail grades,
logging landings, old development sites. The signature is physical — *bare
ground, ringed by forest, connected to a track, no building*.

Land tenure drops from **filter** to **risk score**. Hard exclusion is
reserved for what is costly to get wrong: parks, protected areas, Indigenous
lands, federal/military, active private parcels.

**Why:** tenure-first was too restrictive and missed the real inventory. The
revised promise is honest about what it can guarantee — "you can stop here
without bothering anyone", not "you have the right to be here".

**Consequence:** measured on the island of Newfoundland — 1 121 `landuse=quarry`,
1 499 abandoned/disused railway ways, 13 141 tracks. Level 0 (OSM tags) is
offline, free, and already worth a GPX. Level 1 is a landcover raster; level 2
is multi-date Sentinel-2 NDVI. Tier-3 VLM is likely never needed.

---

## D-004 — Recall against ground truth is the north metric
**2026-08-29**

Of the spots we know are good, how many does the engine find? `make eval`
fails the build when it drops.

**Why:** the second cause of circular development was having no number that
moves. Without one, every feature debate is unresolvable. Recall rather than
precision: an unconfirmable candidate may still be excellent — finding the
unmapped is the entire premise — but a missed known-good spot is a
demonstrable failure.

---

## D-005 — Newfoundland replaces Québec as the proving region
**2026-08-29**

Three months on the island. `ca-nl` is the target; `ca-qc` stays as the
reference implementation.

**Why:** a real deadline and a real user beat any amount of architecture. The
trip is also a labelling campaign — one line in `eval/labels.jsonl` per night
is ground truth that cannot be bought.

**Consequence:** Newfoundland inverts Québec's tenure model. Québec's PATP
gives public land *positively*; on the island the Crown is the default (~95%)
and the useful signal is the exclusion mask. `refine_lands.py` and
`road_zones.py` encode the Québec model implicitly and will need
`land_tenure_model: inclusion | exclusion` in `region.yaml`. This is the
generalisation a second region was always going to force.

---

## D-006 — Beads for tasks, executable specs for behaviour
**2026-08-29**

`bd` (beads) tracks work. Behaviour is specified by code that runs:
`invariants.py`, `spec`-marked tests, and the metric gate.

**Why:** spec-kit was tried on another project and did not stick. It generates
prose specs and does not enforce them — the binding between spec and code is
the agent's diligence, so the spec rots at the first divergence and then stops
being written. Formal methods (Z/B, as in `punt-labs/z-spec`) bind properly,
but pay off on discrete state and invariants; this project's hard parts are
empirical — does this score rank spots like a human would. No Z schema proves
an NDVI threshold finds good campsites.

**Consequence:** adopted from `punt-labs/punt-kit`: scope escalates / defects
descend, `make check` as the single gate, PR as merge gate with review before
it, the two human gates (design ratification, demo), the test-count ratchet.
Not adopted: ethos missions (no team to delegate to), the full standards
corpus (two thirds is plugin distribution), the 11-phase release process.

---

## D-008 — The map reads vector tiles, not whole-region files
**2026-12-12**

The pipeline step `tiles` cuts the map layers (public lands, discovery roads,
paid zones) into PMTiles archives; the browser fetches only the tiles in view
with HTTP Range requests. DuckDB-Wasm is gone from the web app, and with it
the web-site DuckDB init failure noted in D-007.

**Why:** opening `/ca-qc` downloaded ~80 MB (34 MB DuckDB WASM + its spatial
extension + 37 MB of parquet + 6 MB of GeoJSON) and parsed every geometry of
the province before the first layer drew — slow on a phone over LTE, which is
where the map is used. Since D-002 the browser computes nothing, so DuckDB was
only a parquet decoder. The initial view at zoom 7 now needs a few hundred KB.
The tiles are built with GDAL's PMTiles driver (pyogrio, already a dependency),
so the pipeline gained no new tool.
