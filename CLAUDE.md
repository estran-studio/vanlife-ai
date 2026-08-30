# CLAUDE.md — agent protocol for vanlife_ai

Source of truth for how work happens here. `GEMINI.md` and `ARCHITECTURE.md`
describe an earlier design that was abandoned — see `docs/DECISIONS.md`
before believing either of them.

## What this is

A **derived data layer** that finds places to sleep where crowdsourcing is
blank, and a **contextual scoring engine** that ranks them against what the
traveller actually wants to do nearby. The map is delivery, not product.

The value of a spot is relational, never intrinsic: an ordinary gravel pit
2 km from a hike you want beats a beautiful clearing 40 km from anything.

## State, honestly

| | |
|---|---|
| Works | Python pipeline, `ca-qc` shipped (lands, roads, paid-zone mask) |
| Works | Browser extension — iOverlander + AllTrails capture |
| Works | Test + invariant + metric-gate harness (`make check`) |
| Not built | `ca-nl` region · disturbance detector · scoring engine · GPX export |
| Never built | The Rust/WASM core. `packages/core` does not exist. |

## The north metric

**Recall against ground truth** — of the spots we know are good, how many does
the engine find? `make eval`. Nothing is "done" if it does not move or protect
this number.

## What we are NOT building right now

Say so, out loud, if a task drifts toward any of these:

- the Rust/WASM orchestrator, resumable IndexedDB chunks, H3 indexing
- Tauri, or any new app shell
- frontend work beyond what already renders
- VLM / tier-3 vision inference
- CI, release automation, multi-region expansion beyond `ca-nl`

These are not forbidden forever. They are out of scope until the milestone in
`docs/ROADMAP` order says otherwise. Scope escalates, it never creeps.

## Session protocol

1. Read `docs/DECISIONS.md` (what is settled — do not re-litigate) and
   `docs/WORKFLOW.md` (how work flows).
2. `bd ready` for available work. Claim one bead: `bd update <id> --claim`.
3. Work it. `make check` must pass before every commit, no exceptions.
4. Close the bead with what was learned: `bd close <id>`.

If the work has no bead, make one before starting. If it does not fit a bead,
it is not work — it is a decision, and it goes to `docs/DECISIONS.md`.

## Specification discipline

Behaviour is defined by code that runs, never by prose. Three layers:

- **`vanlife_pipeline/invariants.py`** — rules output must always satisfy
  (VL-1…VL-6). Steps call `assert_clean()` before writing. A violation fails
  the run rather than shipping a bad GPX to someone parked in the dark.
- **`tests/*_spec.py`** marked `spec` — executable specification for
  behaviour not built yet. `make spec` shows what is left. A milestone is done
  when its spec tests pass and the marker comes off.
- **`eval/`** — the metric gate, for anything whose right answer is
  statistical. This is the regression suite for the scoring engine.

Writing a metamorphic property beats asserting a magic number: you rarely know
the right score, but you always know that moving closer to an attractor must
not lower it.

## Conventions

- Python 3.10, `uv`, ruff + mypy strict over the typed set in `pyproject.toml`.
  A module joins that set when next touched and never leaves.
- Region behaviour lives in `regions/<id>/*.yaml`, never in code. A constant
  that is true for one region only is a bug.
- Coordinates are EPSG:4326 (lon, lat) at every module boundary.
- Tests never read real regional data — use the `xx-test` fixture region.
