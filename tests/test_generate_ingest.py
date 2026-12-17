import json

import pytest

from govaudit_agent import generator as g
from govaudit_agent.evidence import EvidenceStore
from govaudit_agent.generator import generate, write_dataset


def test_same_seed_gives_identical_files(tmp_path):
    a = write_dataset(generate(seed=11, runs=30, adversarial=True), tmp_path / "a")
    b = write_dataset(generate(seed=11, runs=30, adversarial=True), tmp_path / "b")
    for kind in a:
        assert a[kind].read_bytes() == b[kind].read_bytes(), kind


def test_different_seed_differs(tmp_path):
    a = write_dataset(generate(seed=1), tmp_path / "a")
    b = write_dataset(generate(seed=2), tmp_path / "b")
    assert a["spans"].read_bytes() != b["spans"].read_bytes()


def test_mix_has_each_scripted_scenario():
    ds = generate(seed=7, runs=25, adversarial=True)
    scenarios = [p.scenario for p in ds.plan]
    for s in (g.UNAPPROVED, g.INJECTION, *g.ADVERSARIAL):
        assert scenarios.count(s) == 1
    assert scenarios[0] == g.APPROVED


def test_spans_use_genai_names():
    ds = generate(seed=7)
    spans = ds.spans["resourceSpans"][0]["scopeSpans"][0]["spans"]
    keys = {a["key"] for s in spans for a in s["attributes"]}
    assert {"gen_ai.operation.name", "gen_ai.tool.name", "gen_ai.request.model"} <= keys


def test_ingest_counts_match(tmp_path):
    ds = generate(seed=7, runs=28)
    src = write_dataset(ds, tmp_path / "src")
    with EvidenceStore(tmp_path / "ws" / "evidence.db") as store:
        r = store.ingest_otlp(src["spans"])
        assert r.spans_read == ds.span_count == store.span_count()
        assert r.runs_seen == 28
        assert ds.span_count >= 100


def test_ingest_is_idempotent(tmp_path):
    src = write_dataset(generate(seed=7), tmp_path / "src")
    with EvidenceStore(tmp_path / "evidence.db") as store:
        first = store.ingest_otlp(src["spans"])
        second = store.ingest_otlp(src["spans"])
        assert second.spans_new == 0
        assert store.span_count() == first.spans_new


def test_dropped_runs_stay_in_manifest(tmp_path):
    ds = generate(seed=7, runs=40, drop=3)
    src = write_dataset(ds, tmp_path / "src")
    with EvidenceStore(tmp_path / "evidence.db") as store:
        m = store.ingest_manifest(src["manifest"])
        store.ingest_otlp(src["spans"])
        assert m["run_count"] == 40
        assert len(set(m["run_ids"]) - store.run_ids()) == 3


def test_manifest_count_must_match_ids(tmp_path):
    bad = tmp_path / "manifest.json"
    bad.write_text(json.dumps({"source": "x", "run_count": 2, "run_ids": ["a"]}))
    with EvidenceStore(tmp_path / "evidence.db") as store, pytest.raises(ValueError):
        store.ingest_manifest(bad)
