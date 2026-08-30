"""The metric gate — the specification for anything whose right answer is
statistical rather than logical.

You cannot unit-test "is this gravel pit a good place to sleep". You can pin
the number that says how often the engine finds the spots we already know are
good, and fail the build when that number drops. For the scoring engine, this
file IS the regression suite.

Ground truth lives in `eval/labels.jsonl` (one JSON object per line):

    {"id": "io-1234", "lon": -57.94, "lat": 48.95, "region_id": "ca-nl",
     "verdict": "good", "source": "ioverlander"}

`verdict` is one of: good (worth a night), usable (would do in a pinch),
bad (mapped but unusable — gated, flooded, posted). Only `good` and `usable`
count toward recall; `bad` labels are the negative set.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .invariants import haversine_m
from .spots import Candidate

POSITIVE_VERDICTS = frozenset({"good", "usable"})
DEFAULT_MATCH_RADIUS_M = 250.0
# How far recall may drift down before the gate fails. Small but non-zero:
# re-running against refreshed OSM data moves the number a little.
DEFAULT_EPSILON = 0.02


@dataclass(frozen=True)
class Label:
    id: str
    lon: float
    lat: float
    region_id: str
    verdict: str
    source: str = ""

    @property
    def is_positive(self) -> bool:
        return self.verdict in POSITIVE_VERDICTS


@dataclass(frozen=True)
class Metrics:
    region_id: str
    n_labels: int
    n_candidates: int
    n_matched: int
    recall: float

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_labels(path: Path, region_id: str | None = None) -> list[Label]:
    """Read labels.jsonl. Missing file means no ground truth yet, not an error."""
    if not path.exists():
        return []
    labels: list[Label] = []
    for line_no, raw in enumerate(path.read_text().splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            labels.append(Label(**json.loads(line)))
        except (json.JSONDecodeError, TypeError) as exc:
            raise ValueError(f"{path}:{line_no}: malformed label — {exc}") from exc
    if region_id is not None:
        labels = [lab for lab in labels if lab.region_id == region_id]
    return labels


def recall(
    candidates: Sequence[Candidate],
    labels: Sequence[Label],
    *,
    region_id: str = "",
    match_radius_m: float = DEFAULT_MATCH_RADIUS_M,
) -> Metrics:
    """Fraction of known-good spots that some candidate lands near.

    Recall, not precision, is the number that matters: a candidate we cannot
    confirm may still be excellent — the whole premise is finding places
    nobody has mapped. A missed known-good spot, on the other hand, is a
    demonstrable failure of the detector.
    """
    positives = [lab for lab in labels if lab.is_positive]
    matched = sum(
        1
        for lab in positives
        if any(
            haversine_m(c.lon, c.lat, lab.lon, lab.lat) <= match_radius_m
            for c in candidates
        )
    )
    return Metrics(
        region_id=region_id,
        n_labels=len(positives),
        n_candidates=len(candidates),
        n_matched=matched,
        recall=(matched / len(positives)) if positives else 0.0,
    )


def load_baseline(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    data: dict[str, Any] = json.loads(path.read_text())
    return data


def check_regression(
    metrics: Metrics, baseline: dict[str, Any], epsilon: float = DEFAULT_EPSILON
) -> str | None:
    """Return a failure message, or None when the metric held.

    An absent baseline is not a failure — it is the first run. Record it.
    """
    prior = baseline.get(metrics.region_id, {}).get("recall")
    if prior is None:
        return None
    if metrics.recall < prior - epsilon:
        return (
            f"recall regression in {metrics.region_id}: "
            f"{metrics.recall:.3f} < {prior:.3f} - {epsilon:.3f}"
        )
    return None


def _load_candidates(path: Path) -> list[Candidate]:
    """Read scored candidates from the pipeline's GeoJSON output."""
    from .spots import Signal, Tenure

    payload = json.loads(path.read_text())
    out: list[Candidate] = []
    for feat in payload.get("features", []):
        lon, lat = feat["geometry"]["coordinates"][:2]
        props = feat.get("properties", {})
        out.append(
            Candidate(
                id=str(props.get("id", "")),
                lon=float(lon),
                lat=float(lat),
                signal=Signal(props.get("signal", Signal.LANDCOVER_BARE.value)),
                tenure=Tenure(props.get("tenure", Tenure.UNKNOWN.value)),
                road_distance_m=props.get("road_distance_m"),
                score=props.get("score"),
                region_id=str(props.get("region_id", "")),
            )
        )
    return out


def main(argv: Sequence[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parents[3]
    parser = argparse.ArgumentParser(prog="vanlife-eval")
    parser.add_argument("--region", default=None, help="Region id; default: every region with labels")
    parser.add_argument("--labels", type=Path, default=repo_root / "eval" / "labels.jsonl")
    parser.add_argument("--baseline", type=Path, default=repo_root / "eval" / "baseline.json")
    parser.add_argument("--radius", type=float, default=DEFAULT_MATCH_RADIUS_M)
    parser.add_argument("--epsilon", type=float, default=DEFAULT_EPSILON)
    parser.add_argument("--update", action="store_true", help="Record current metrics as the new baseline")
    args = parser.parse_args(argv)

    labels = load_labels(args.labels)
    if not labels:
        print(f"  eval: no ground truth yet ({args.labels} empty or missing) — gate skipped")
        return 0

    region_ids = [args.region] if args.region else sorted({lab.region_id for lab in labels})
    baseline = load_baseline(args.baseline)
    failures: list[str] = []
    results: dict[str, Any] = dict(baseline)

    for region_id in region_ids:
        candidates_path = (
            repo_root / "packages" / "data-pipeline" / "output" / region_id / "candidates.geojson"
        )
        if not candidates_path.exists():
            print(f"  eval: {region_id} — no candidates.geojson yet, skipped")
            continue
        metrics = recall(
            _load_candidates(candidates_path),
            [lab for lab in labels if lab.region_id == region_id],
            region_id=region_id,
            match_radius_m=args.radius,
        )
        print(
            f"  eval: {region_id} — recall {metrics.recall:.3f} "
            f"({metrics.n_matched}/{metrics.n_labels} known spots, "
            f"{metrics.n_candidates} candidates)"
        )
        failure = check_regression(metrics, baseline, args.epsilon)
        if failure:
            failures.append(failure)
        results[region_id] = metrics.as_dict()

    if args.update:
        args.baseline.parent.mkdir(parents=True, exist_ok=True)
        args.baseline.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
        print(f"  eval: baseline written to {args.baseline}")
        return 0

    for failure in failures:
        print(f"  FAIL {failure}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
