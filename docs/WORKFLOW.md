# Workflow

Adapted from the Punt Labs workflow standard, cut down for one person with a
deadline. Two loops, not three — the innermost is one agent session.

```
Level 1 — Backlog     one iteration = one batch of beads       (bd)
  Level 2 — Change    one iteration = one branch, one merge
    Level 3 — Session one iteration = one bead, worked to done
```

## The two flow rules

These are the whole point. Everything else is detail.

> **Scope escalates up, never down.** A session that uncovers a bigger problem
> grows its change. A change that uncovers genuinely new work files a bead.
> Never demote mid-flight, never quietly widen.

> **Defects flow down, never up.** Anything found while a change is open is
> fixed in that change — never deferred as a "follow-up bead".

The first forbids silent drift. The second forbids infinite deferral. Between
them they are the mechanical cure for developing in circles.

## The gate

`make check` — lint, types, tests, metric gate. Before every commit. No
exceptions, no partial runs, no "I'll fix it in the next commit".

Red `make check` is not a status to report; it is work that is not finished.

## Where human judgement binds

Two gates, and neither is a diff review:

1. **Design ratification** — before code exists. Direction is ruled on when a
   milestone opens, not renegotiated while it is being built.
2. **The demo** — after it runs. For anything user-facing, look at the actual
   output: the GPX in OsmAnd, the candidates on a map. What ran, not what
   changed.

Reading diffs is optional and non-gating. That is the whole payoff of the test
harness: without it every agent diff must be read, which is exhausting, so it
stops happening, so the work drifts.

## Ratchets

Things that only tighten:

- **Test count never decreases.** `pytest --co -q` before and after.
- **The typed set only grows.** A module joins `[tool.mypy] files` when next
  touched and never leaves.
- **Lint rules are added, never removed.** Current set: `E4 E7 E9 F I B UP`.
- **The eval baseline moves down only deliberately** — a documented
  precision/recall trade or refreshed source data. Never to green a red build.

## A milestone is done when

- its `spec`-marked tests pass and the marker is removed
- `make check` is green
- the demo has been seen
- `docs/DECISIONS.md` records anything decided along the way

## Branch and commit

Work on a branch, never straight to `main`. Small commits, each one passing
`make check`. Merge when the milestone is done — a PR when it is worth a
second opinion from CodeRabbit or Copilot, a fast-forward when it is not.

Remote review is a second opinion on already-clean code, never the primary
gate.
