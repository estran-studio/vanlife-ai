# eval — the metric gate

`labels.jsonl` is ground truth. `baseline.json` records the recall the engine
last achieved against it. `make check` fails if recall drops more than
epsilon (default 0.02) below the recorded value.

```bash
make eval                # measure, compare to baseline, fail on regression
make eval-update         # accept the current numbers as the new baseline
```

Update the baseline **only** when the drop is understood and intended — a
deliberate precision/recall trade, or refreshed source data. Never to make a
red build go green.

Collecting labels:

- before a trip: scrape iOverlander/AllTrails with the browser extension
- during a trip: one line per night, `"source": "trip"` — these are the only
  labels that reflect what actually works
