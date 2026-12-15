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
| Works | Area steps (`--near LAT,LON`): `ski_networks` (GPX + modelled snow), `candidates` (level-0 quarry / abandoned rail / track entries → `*.candidates.jsonl`) |
| Works | Scoring engine (SC-1…8, spec tests green) and `plan`: ranked sleep waypoints + ski starts → `<name>.plan.gpx` |
| Not built | `ca-nl` region · landcover/NDVI detector · hiking attractors · ground-truth labels |
| Never built | The Rust/WASM core. `packages/core` does not exist. |

Proving region and sport order: see D-007 (Gaspésie / `ca-qc`; cross-country
skiing, then hiking).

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

These are not forbidden forever. They are out of scope until the bead chain
(`bd ready` order) says otherwise. Scope escalates, it never creeps.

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


<!-- BEGIN BEADS INTEGRATION v:1 profile:minimal hash:1105d646 -->
## Beads Issue Tracker

This project uses **bd (beads)** for issue tracking. Run `bd prime` to see full workflow context and commands.

### Quick Reference

```bash
bd ready              # Find available work
bd show <id>          # View issue details
bd update <id> --claim  # Claim work
bd close <id>         # Complete work
```

### Rules

- Use `bd` for ALL task tracking — do NOT use TodoWrite, TaskCreate, or markdown TODO lists
- Run `bd prime` for detailed command reference and session close protocol
- Use `bd remember` for persistent knowledge — do NOT use MEMORY.md files

**Architecture in one line:** issues live in a local Dolt DB; sync uses `refs/dolt/data` on your git remote; `.beads/issues.jsonl` is a passive export. See https://github.com/gastownhall/beads/blob/main/docs/core-concepts/sync-concepts.md for details and anti-patterns.

## Agent Context Profiles

The managed Beads block is task-tracking guidance, not permission to override repository, user, or orchestrator instructions.

- **Conservative (default)**: Use `bd` for task tracking. Do not run git commits, git pushes, or Dolt remote sync unless explicitly asked. At handoff, report changed files, validation, and suggested next commands.
- **Minimal**: Keep tool instruction files as pointers to `bd prime`; use the same conservative git policy unless active instructions say otherwise.
- **Team-maintainer**: Only when the repository explicitly opts in, agents may close beads, run quality gates, commit, and push as part of session close. A current "do not commit" or "do not push" instruction still wins.

## Session Completion

This protocol applies when ending a Beads implementation workflow. It is subordinate to explicit user, repository, and orchestrator instructions.

1. **File issues for remaining work** - Create beads for anything that needs follow-up
2. **Run quality gates** (if code changed) - Tests, linters, builds
3. **Update issue status** - Close finished work, update in-progress items
4. **Handle git/sync by active profile**:
   ```bash
   # Conservative/minimal/default: report status and proposed commands; wait for approval.
   git status

   # Team-maintainer opt-in only, unless current instructions forbid it:
   git pull --rebase
   git push
   git status
   ```
5. **Hand off** - Summarize changes, validation, issue status, and any blocked sync/commit/push step

**Critical rules:**
- Explicit user or orchestrator instructions override this Beads block.
- Do not commit or push without clear authority from the active profile or the current user request.
- If a required sync or push is blocked, stop and report the exact command and error.
<!-- END BEADS INTEGRATION -->
