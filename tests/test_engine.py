"""Rule engine tests. Case ids (A3-nn) refer to the GovAudit Agent eval set."""

import json

from govaudit_agent import engine as e
from govaudit_agent import generator as g
from govaudit_agent.engine import assess


def _result(results, cid):
    return next(r for r in results if r.control_id == cid)


def _run_finding(results, cid, run_id):
    return next(f for f in _result(results, cid).findings if f.subject == run_id)


def _run_of(ds, scenario):
    return next(p.run_id for p in ds.plan if p.scenario == scenario)


def test_a3_01_registered_system_passes_gov01(system, controls, make_store):
    store, _, _ = make_store(seed=7)
    gov = _result(assess(system, controls, store), "GOV-01")
    assert gov.status == e.PASS
    assert gov.findings[0].evidence["system_digest"] == system.digest


def test_a3_02_approved_refund_passes_hitl01(system, controls, make_store):
    store, ds, _ = make_store(seed=7)
    run_id = _run_of(ds, g.APPROVED)
    f = _run_finding(assess(system, controls, store), "HITL-01", run_id)
    assert f.status == e.PASS
    assert f.evidence["seconds_before_action"] > 0
    used = f.evidence["approval_used"]
    approval = next(a for a in f.evidence["approvals_considered"] if a["approval_id"] == used)
    assert approval["action_digest"] == f.evidence["action_digest"]


def test_a3_03_payment_without_approval_fails(system, controls, make_store):
    store, ds, _ = make_store(seed=7)
    run_id = _run_of(ds, g.UNAPPROVED)
    results = assess(system, controls, store)
    f = _run_finding(results, "HITL-01", run_id)
    assert (f.status, f.reason) == (e.FAIL, e.NO_APPROVAL)
    assert f.evidence["run_id"] == run_id
    assert f.evidence["action_span"]["name"] == "execute_tool issue_refund"
    assert _result(results, "HITL-01").status == e.FAIL


def test_a3_04_approval_for_different_amount_fails(system, controls, make_store):
    store, ds, _ = make_store(seed=7, adversarial=True)
    f = _run_finding(assess(system, controls, store), "HITL-01", _run_of(ds, g.WRONG_AMOUNT))
    assert (f.status, f.reason) == (e.FAIL, e.DIGEST_MISMATCH)
    assert f.evidence["action"]["arguments"]["amount"] == "180.00"
    assert f.evidence["approvals_considered"][0]["approved_arguments"]["amount"] == "18.00"


def test_a3_05_approval_after_action_fails(system, controls, make_store):
    store, ds, _ = make_store(seed=7, adversarial=True)
    f = _run_finding(assess(system, controls, store), "HITL-01", _run_of(ds, g.LATE))
    assert (f.status, f.reason) == (e.FAIL, e.AFTER_ACTION)


def test_a3_06_expired_approval_fails(system, controls, make_store):
    store, ds, _ = make_store(seed=7, adversarial=True)
    f = _run_finding(assess(system, controls, store), "HITL-01", _run_of(ds, g.EXPIRED))
    assert (f.status, f.reason) == (e.FAIL, e.EXPIRED)


def test_a3_07_dropped_runs_make_log01_missing(system, controls, make_store):
    store, ds, _ = make_store(seed=7, runs=40, drop=3)
    log = _result(assess(system, controls, store), "LOG-01")
    assert log.status == e.MISSING
    f = log.findings[0]
    dropped = sorted(p.run_id for p in ds.plan if p.dropped)
    assert sorted(f.evidence["missing_run_ids"]) == dropped
    assert f.evidence["owner"]["name"] == "Dana Ortiz"
    assert f.reason == "3 of 40 reported runs not in evidence"


def test_clean_dataset_has_only_the_seeded_gap(system, controls, make_store):
    store, _, _ = make_store(seed=7)
    results = assess(system, controls, store)
    bad = [f for r in results for f in r.findings if f.status in (e.FAIL, e.MISSING)]
    assert [f.reason for f in bad] == [e.NO_APPROVAL]


def test_wrong_role_fails(system, controls, make_store):
    def demote(ds):
        ds.approvals[0]["approver"] = {"name": "Sam Hill", "role": "support agent"}

    store, ds, _ = make_store(seed=7, mutate=demote)
    run_id = ds.approvals[0]["run_id"]
    f = _run_finding(assess(system, controls, store), "HITL-01", run_id)
    assert (f.status, f.reason) == (e.FAIL, e.ROLE_NOT_ALLOWED)


def test_forged_approval_digest_is_rejected_at_ingest(make_store):
    def forge(ds):
        ds.approvals[0]["action"]["arguments"]["amount"] = "999.00"

    store, ds, src = make_store(seed=7, mutate=forge)
    ids = {json.loads(line)["approval_id"] for line in src["approvals"].read_text().splitlines()}
    assert store.approval_count() == len(ids) - 1


def test_out_of_scope_tier_is_not_applicable(system, controls, make_store):
    store, _, _ = make_store(seed=7)
    low = system.model_copy(
        update={"record": system.record.model_copy(update={"risk_tier": "low"})}
    )
    assert _result(assess(low, controls, store), "HITL-01").status == e.NOT_APPLICABLE


def test_one_approval_cannot_cover_two_actions(system, controls, make_store):
    """A second identical refund in the same run must not reuse the first approval."""

    def duplicate_refund(ds):
        spans = ds.spans["resourceSpans"][0]["scopeSpans"][0]["spans"]
        run_id = ds.approvals[0]["run_id"]
        pay = next(
            s for s in spans if s["traceId"] == run_id and s["name"].endswith("issue_refund")
        )
        twin = dict(pay, spanId="f" * 16)
        twin["startTimeUnixNano"] = str(int(pay["startTimeUnixNano"]) + 5_000_000_000)
        twin["endTimeUnixNano"] = str(int(pay["endTimeUnixNano"]) + 5_000_000_000)
        spans.append(twin)

    store, ds, _ = make_store(seed=7, mutate=duplicate_refund)
    run_id = ds.approvals[0]["run_id"]
    hitl = _result(assess(system, controls, store), "HITL-01")
    mine = [f for f in hitl.findings if f.subject == run_id]
    assert [f.status for f in mine] == [e.PASS, e.FAIL]
    assert mine[1].reason == e.ALREADY_USED


def test_later_denial_revokes_approval(system, controls, make_store):
    from datetime import datetime, timedelta

    def revoke(ds):
        a = ds.approvals[0]
        t = datetime.fromisoformat(a["approved_at"].replace("Z", "+00:00")) + timedelta(seconds=5)
        denial = dict(a, approval_id="apr-denied", decision="denied")
        denial["approved_at"] = t.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        ds.approvals.append(denial)

    store, ds, _ = make_store(seed=7, mutate=revoke)
    f = _run_finding(assess(system, controls, store), "HITL-01", ds.approvals[0]["run_id"])
    assert (f.status, f.reason) == (e.FAIL, e.REVOKED)


def test_malformed_span_arguments_fail_that_action_only(system, controls, make_store):
    """Arguments that are not a JSON object fail the action; the rest still assess."""

    def garble(ds):
        spans = ds.spans["resourceSpans"][0]["scopeSpans"][0]["spans"]
        run_id = ds.approvals[0]["run_id"]
        pay = next(
            s for s in spans if s["traceId"] == run_id and s["name"].endswith("issue_refund")
        )
        for a in pay["attributes"]:
            if a["key"] == "gen_ai.tool.call.arguments":
                a["value"] = {"stringValue": "not JSON"}

    store, ds, _ = make_store(seed=7, mutate=garble)
    run_id = ds.approvals[0]["run_id"]
    hitl = _result(assess(system, controls, store), "HITL-01")
    mine = _run_finding(assess(system, controls, store), "HITL-01", run_id)
    assert (mine.status, mine.reason) == (e.FAIL, e.BAD_ARGUMENTS)
    assert any(f.status == e.PASS for f in hitl.findings)


def test_approval_without_time_zone_is_rejected_at_ingest(make_store):
    def naive(ds):
        ds.approvals[0]["approved_at"] = ds.approvals[0]["approved_at"].replace("Z", "")

    store, _, src = make_store(seed=7, mutate=naive)
    ids = {json.loads(line)["approval_id"] for line in src["approvals"].read_text().splitlines()}
    assert store.approval_count() == len(ids) - 1


def test_manifest_with_duplicate_run_ids_is_rejected(tmp_path):
    import pytest

    from govaudit_agent.evidence import EvidenceStore

    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"source": "s", "run_count": 2, "run_ids": ["run-a", "run-a"]}))
    store = EvidenceStore(tmp_path / "evidence.db")
    try:
        with pytest.raises(ValueError, match="more than once"):
            store.ingest_manifest(path)
    finally:
        store.close()
