"""The metric gate is itself specified — an untested gate guarantees nothing."""
from __future__ import annotations

import json

import pytest

from tests.factories import build_candidate as _c
from vanlife_pipeline.evaluation import (
    Label,
    Metrics,
    check_regression,
    load_labels,
    recall,
)

NL = "ca-nl"


def _label(id: str, lon: float, lat: float, verdict: str = "good") -> Label:
    return Label(id=id, lon=lon, lat=lat, region_id=NL, verdict=verdict, source="test")


# --- recall ----------------------------------------------------------------

def test_recall_is_one_when_every_known_spot_is_found():
    labels = [_label("l1", -29.5, 40.5), _label("l2", -29.6, 40.6)]
    cands = [_c(lon=-29.5, lat=40.5), _c(lon=-29.6, lat=40.6)]
    assert recall(cands, labels, region_id=NL).recall == pytest.approx(1.0)


def test_recall_is_zero_when_nothing_is_found():
    labels = [_label("l1", -29.5, 40.5)]
    assert recall([_c(lon=-29.0, lat=41.0)], labels, region_id=NL).recall == 0.0


def test_recall_counts_a_spot_once_even_with_several_nearby_candidates():
    """Three candidates around one pit must not inflate the score."""
    labels = [_label("l1", -29.5, 40.5), _label("l2", -29.9, 40.9)]
    cluster = [_c(lon=-29.5, lat=40.5), _c(lon=-29.5001, lat=40.5), _c(lon=-29.5, lat=40.5002)]
    metrics = recall(cluster, labels, region_id=NL)
    assert metrics.n_matched == 1
    assert metrics.recall == pytest.approx(0.5)


def test_match_radius_is_respected():
    labels = [_label("l1", -29.5, 40.5)]
    # ~222 m north of the label.
    near = [_c(lon=-29.5, lat=40.502)]
    assert recall(near, labels, region_id=NL, match_radius_m=250).recall == 1.0
    assert recall(near, labels, region_id=NL, match_radius_m=100).recall == 0.0


def test_bad_verdicts_are_excluded_from_the_positive_set():
    labels = [_label("l1", -29.5, 40.5), _label("l2", -29.6, 40.6, verdict="bad")]
    metrics = recall([_c(lon=-29.5, lat=40.5)], labels, region_id=NL)
    assert metrics.n_labels == 1, "a spot labelled bad is not something to find"
    assert metrics.recall == pytest.approx(1.0)


def test_usable_counts_as_positive():
    labels = [_label("l1", -29.5, 40.5, verdict="usable")]
    assert recall([_c(lon=-29.5, lat=40.5)], labels, region_id=NL).recall == 1.0


def test_no_labels_yields_zero_not_a_crash():
    assert recall([_c()], [], region_id=NL).recall == 0.0


# --- labels file -----------------------------------------------------------

def test_load_labels_reads_jsonl_and_skips_blanks_and_comments(tmp_path):
    path = tmp_path / "labels.jsonl"
    path.write_text(
        "# a comment\n"
        '{"id":"a","lon":-29.5,"lat":40.5,"region_id":"ca-nl","verdict":"good"}\n'
        "\n"
        '{"id":"b","lon":-29.6,"lat":40.6,"region_id":"ca-qc","verdict":"bad"}\n'
    )
    assert len(load_labels(path)) == 2
    assert [lab.id for lab in load_labels(path, region_id="ca-nl")] == ["a"]


def test_missing_labels_file_is_not_an_error(tmp_path):
    assert load_labels(tmp_path / "nope.jsonl") == []


def test_malformed_label_names_the_line(tmp_path):
    path = tmp_path / "labels.jsonl"
    path.write_text('{"id":"a"}\n{ not json\n')
    with pytest.raises(ValueError, match=r"labels\.jsonl:1"):
        load_labels(path)


# --- the regression gate ---------------------------------------------------

def _metrics(value: float) -> Metrics:
    return Metrics(region_id=NL, n_labels=10, n_candidates=100, n_matched=int(value * 10), recall=value)


def test_no_baseline_is_not_a_regression():
    """The first run records; it does not fail."""
    assert check_regression(_metrics(0.4), {}) is None


def test_improvement_passes():
    assert check_regression(_metrics(0.8), {NL: {"recall": 0.6}}) is None


def test_drop_within_epsilon_passes():
    """Refreshed OSM data moves the number a little; that is not a regression."""
    assert check_regression(_metrics(0.59), {NL: {"recall": 0.60}}, epsilon=0.02) is None


def test_drop_beyond_epsilon_fails_with_the_numbers_in_the_message():
    failure = check_regression(_metrics(0.40), {NL: {"recall": 0.60}}, epsilon=0.02)
    assert failure is not None
    assert "0.400" in failure and "0.600" in failure and NL in failure


def test_baseline_for_another_region_does_not_gate_this_one():
    assert check_regression(_metrics(0.1), {"ca-qc": {"recall": 0.9}}) is None


def test_metrics_serialize_for_the_baseline_file():
    payload = json.dumps({NL: _metrics(0.5).as_dict()})
    assert json.loads(payload)[NL]["recall"] == 0.5
