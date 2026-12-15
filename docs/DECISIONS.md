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

## D-007 — Gaspésie is the proving region for the sports extension; D-005 amended
**2026-12-10**

Scope widens from "where to sleep" to "where to sleep *and* where to do my
sports", in this order: **cross-country skiing, then hiking**. Proving region
for this extension is `ca-qc` (Gaspésie), not `ca-nl`.

**Why (new evidence vs D-005):** the traveller is in Gaspésie in winter, with a
working prototype (Sainte-Anne-des-Monts ski networks: tracks → paid-zone and
MERN WMS exclusion → access gap → elevation → modelled snow depth → GPX).
`ca-qc` is the only shipped region; `ca-nl` has config only, and cross-country
skiing cannot be checked there now. Labels (D-004) come from where the person
actually is. D-005's reason was a real deadline and a real user — that still
holds, it just points at Gaspésie this season.

**Unchanged:** Newfoundland remains the target for the island trip and the
inclusion/exclusion tenure model (commit 75ff292) stays. Delivery stays a GPX
(D-001); the web-site DuckDB init failure is frontend and out of scope.
Tracking stays `bd` (D-006); there is no `docs/ROADMAP` — milestone order is a
chain of beads.

**Consequences (each is a bead):**
- OSM source moves from Overpass (this machine is banned) to a Geofabrik
  extract; `roads_osm` in `regions/ca-qc/sources.yaml` changes type.
- The exclusion mask must include réserves fauniques and ZEC (structured
  wildlife territories). Today they are caught only by the prototype's
  per-point MERN WMS query and a `NOM_ZONE` regex — neither is in
  `paid_zones`, so the shipped mask is wrong for sleeping, not just skiing.
- The prototype in `/tmp/stanne.py` hard-codes Québec paths, a 35 km radius and
  a point; it is a spike, not a pipeline step.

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

---

## D-009 — "Public land" for sleeping and skiing means non-municipal public land
**2026-12-14**

Area steps (`ski_networks`, `candidates`) draw tracks from
`discovery_zones.parquet` and grant `Tenure.CROWN` only inside
`quebec_tde_refined.parquet` — free PATP polygons *minus* organised
municipalities. A candidate in a municipality is `UNKNOWN`, never CROWN.

**Why:** `refine_lands` always subtracted municipalities, but
`discovery_zones` was meant to and did not: it transformed roads to EPSG:4269
(DuckDB returns lat/lon) and tested them against municipalities read as
lon/lat, so nothing ever intersected. Around Rimouski 128 of 148 km of the
"public-land tracks" lay inside municipalities, and `discovery_zones.parquet`
shrank from 58 664 to 21 480 ways once fixed (`always_xy := true`). The first
ski GPX for Rimouski (16 networks) and Matane (18) were mostly municipal
tracks; they are now 1 network each.

**Open cost, not decided:** in the Bas-Saint-Laurent much public land is
inside municipalities ("Territoire morcelé", mosaic of lots). About 87 of
those 148 km were on raw free PATP polygons. Excluding them is the safe side
of the D-003 trade (missed spot vs. trespass); revisit only with labelled
nights that show a recall loss.

---

## D-010 — The site shows area plans; the frontend exception is data-driven
**2026-12-14**

`apps/web` gained one section, "Dormir + ski": it reads `areas.json` and
`area_<name>.geojson` that the pipeline's `plan` step writes, and draws ranked
sleep spots, snowy ski starts and ski tracks. No file, no section.

The options panel is a sidebar drawer — docked and collapsible on wide screens,
an overlay on narrow ones (closed by default) — with accordion sections:
Dormir + ski (areas, ranked spot list, public-land filter), Routes, Terres
libres, Payant, Mes lieux. Sections and drawer state persist in localStorage.

**Why:** the owner asked to review the output in the existing site rather than
in a throwaway page, and `CLAUDE.md`'s "no frontend beyond what renders" had
been applied without asking — it cost a detour. The exception is narrow: no
scoring or geometry in the browser (D-002), structured properties in the
GeoJSON with the text formatted client-side through `labels.*.json`, and the
GPX stays the delivery that matters (D-001).

---

## D-011 — The paid mask reads the MFFP wildlife-territory layer, not PATP names
**2026-12-14**

`paid_zones` now ingests `Territoires_Fauniques_Structures.shp` (Données
Québec, MFFP, CC-BY-NC-ND): 450 polygons — ZEC, réserves fauniques,
pourvoiries à droits exclusifs, refuges, petits lacs aménagés, aires
fauniques communautaires. Every type is a hard bar. A declared source whose
file is missing raises.

**Why:** the earlier fix (name prefixes over PATP, vl-732) was not enough.
PATP holds only fragments of these territories: 3 of 50 Rimouski candidates,
one of them `crown`, were inside the Zec du Bas-Saint-Laurent / Réserve
faunique Duchénier according to the MERN WMS, yet in no PATP polygon of that
name. After the change the same check flags 0 of 47 candidates and 0 of 86
sampled ski-track points (Rimouski and Matane). `paid_zones.geojson` grew from
476 to 926 features. The mask is also grown by its 100 m simplification
tolerance wherever area steps read it.

**Verification stays external:** the WMS check is a network call, so it is a
manual audit (`GetFeatureInfo` on the output points), not part of `make check`.

---

## D-012 — Winter access and discretion are estimated, scored, and shown as estimates
**2026-12-14**

No dataset says which Québec roads are plowed (0 `winter_service` /
`snowplowing` tags in 25 000 OSM ways between Rimouski and Matane). Winter
reach is therefore *inferred*: AQréseau `Gestion` + `ClsRte` give a class per
segment — Transports Québec arteries `plowed`; municipal collectors, and
municipal local roads with a year-round dwelling within 60 m, `likely`; forest
(`FORET`), resource-access and dwelling-less roads `uncertain`; private
`unlikely`. The *reach* is every segment joined to the provincial network
through roads at least `likely`; a place's *walk-in* is the network distance
from where that reach ends. Forest roads are never `plowed`.

Three corrections after first delivery (all visible on the map): ferries
(`Liaison maritime`) and pedestrian streets are dropped from the network —
left in, the graph "walked" across the river; a municipal local road is
`likely` if it lies on the shortest path from the plowed network to a house
(a municipality plows to its last house), not only if a house is beside that
very segment, which stranded everything behind a gap between two houses; and
the roads layer shows only the plowing frontier (the last plowed stretch and
the roads beyond it) within 12 km of a snowy ski start and 3 km of a ranked
spot, not the whole network.

Discretion is `(1 − e^(−nearest building / 250 m)) · e^(−buildings within 500 m / 8)`,
from OSM footprints. Both enter the score (`discretion` weight 0.15 always;
`winter` weight 0.3 only when a ski network has snow) as ordinary metamorphic
terms (SC-9, SC-10), and the site draws the roads by class with the label
"estimate, not an observation".

**Why:** the first answer to "can I drive to the ski start" was "unknown" for
both networks we had; both start on forest-managed roads (Rimouski: Route 298,
~4.4 km of walk beyond likely plowing). Better an honest class and a walk-in
distance than silence or a false green line.

**Not yet:** the traveller's own observations ("stopped here, snow") are the
only real ground truth and are not captured; thresholds (60 m, 250 m, 500 m,
weights) are untuned until labelled nights exist (D-004). AQréseau is now always
downloaded for ca-qc (it was a fallback). scipy is not used: its wheel fails to
load on this machine, and the graph work is a few lines of union-find/Dijkstra.
