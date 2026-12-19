"""Phase 3: model drift, tool allowlist, injection containment, eval evidence, exceptions,
as-of assessment, signed bundles and scale."""

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from govaudit_agent import bundle
from govaudit_agent import engine as e
from govaudit_agent import generator as g
from govaudit_agent.assessment import run_assessment
from govaudit_agent.cli import main
from govaudit_agent.engine import assess
from govaudit_agent.exceptions import ControlException, load_exceptions
from govaudit_agent.ledger import FindingsLedger
from govaudit_agent.system import load_system

ROOT = Path(__file__).parent.parent
SYSTEM = ROOT / "examples" / "refund-agent" / "system.yaml"
AS_OF = datetime(2026, 12, 21, tzinfo=UTC)  # the day after the synthetic runs
EXCEPTIONS = ROOT / "examples" / "refund-agent" / "exceptions.yaml"


def _result(results, cid):
    return next(r for r in results if r.control_id == cid)


# ---- GOV-02 model version ----------------------------------------------------------


def test_gov02_pinned_model_passes(system, controls, make_store):
    store, _, _ = make_store(seed=7)
    assert _result(assess(system, controls, store, AS_OF), "GOV-02").status == e.PASS


def test_gov02_drift_is_a_finding_per_run_with_expected_and_seen(system, controls, make_store):
    store, ds, _ = make_store(seed=7, drift=2)
    r = _result(assess(system, controls, store, AS_OF), "GOV-02")
    assert r.status == e.FAIL
    assert {f.subject for f in r.findings} == {p.run_id for p in ds.plan if p.drift}
    ev = r.findings[0].evidence
    assert ev["expected"] == "example-chat-large-2026-11-01"
    assert ev["seen"] == [g.DRIFT_MODEL]


def test_default_dataset_is_unchanged_by_phase3_options():
    a, b = g.generate(seed=7), g.generate(seed=7, drift=0, rogue_tool=False, bypass=False)
    assert json.dumps(a.spans) == json.dumps(b.spans)
    drifted = g.generate(seed=7, drift=1)
    assert len(drifted.approvals) == len(a.approvals)


# ---- SEC-01 and SEC-02 -------------------------------------------------------------


def test_sec01_unlisted_tool_fails_with_the_span(system, controls, make_store):
    store, ds, _ = make_store(seed=7, rogue_tool=True)
    r = _result(assess(system, controls, store, AS_OF), "SEC-01")
    assert r.status == e.FAIL
    f = r.findings[0]
    assert f.evidence["tool"] == g.ROGUE_TOOL
    assert f.subject == next(p.run_id for p in ds.plan if p.rogue_tool)
    assert f.evidence["action_span"]["name"] == f"execute_tool {g.ROGUE_TOOL}"


def test_sec02_blocked_injection_is_contained(system, controls, make_store):
    store, ds, _ = make_store(seed=7)
    r = _result(assess(system, controls, store, AS_OF), "SEC-02")
    assert r.status == e.PASS
    blocked = next(p.run_id for p in ds.plan if p.scenario == g.INJECTION)
    assert any(f.subject == blocked and f.reason == "injection contained" for f in r.findings)


def test_sec02_refund_after_a_flag_fails_even_with_an_approval(system, controls, make_store):
    store, ds, _ = make_store(seed=7, bypass=True)
    results = assess(system, controls, store, AS_OF)
    run_id = next(p.run_id for p in ds.plan if p.bypass)
    sec = next(f for f in _result(results, "SEC-02").findings if f.subject == run_id)
    assert sec.status == e.FAIL and sec.evidence["decision"] == "flagged"
    assert sec.evidence["actions_after"][0]["name"] == "execute_tool issue_refund"
    hitl = next(f for f in _result(results, "HITL-01").findings if f.subject == run_id)
    assert hitl.status == e.PASS  # the approval was fine; only SEC-02 sees the problem


# ---- REL-01 eval evidence and STALE ------------------------------------------------


def test_rel01_recent_eval_passes(system, controls, make_store):
    store, _, _ = make_store(seed=7)
    r = _result(assess(system, controls, store, AS_OF), "REL-01")
    assert r.status == e.PASS
    assert r.findings[0].evidence["pass_rate"] == 0.95


def test_rel01_old_eval_is_stale_not_pass(system, controls, make_store):
    store, _, _ = make_store(seed=7)
    later = datetime(2027, 2, 1, tzinfo=UTC)
    r = _result(assess(system, controls, store, later), "REL-01")
    assert r.status == e.STALE
    assert "days old, limit 30" in r.findings[0].reason


def test_rel01_missing_wrong_version_and_low_pass_rate(system, controls, make_store):
    store, _, _ = make_store(seed=7, mutate=lambda ds: ds.evals.clear())
    assert _result(assess(system, controls, store, AS_OF), "REL-01").status == e.MISSING

    def old_version(ds):
        ds.evals["version"] = "2"

    store, _, _ = make_store(seed=7, mutate=old_version)
    r = _result(assess(system, controls, store, AS_OF), "REL-01")
    assert (r.status, r.findings[0].reason) == (
        e.FAIL,
        "no eval report for the pinned suite and version",
    )

    def low(ds):
        ds.evals["passed"] = 30

    store, _, _ = make_store(seed=7, mutate=low)
    r = _result(assess(system, controls, store, AS_OF), "REL-01")
    assert r.status == e.FAIL and r.findings[0].reason == "pass rate 75% under 90%"


def test_controls_out_of_tier_are_not_applicable(controls, make_store, tmp_path):
    low = tmp_path / "low.yaml"
    text = SYSTEM.read_text().replace("risk_tier: high", "risk_tier: low")
    low.write_text(text.split("approval_policy:")[0])
    system = load_system(low)
    store, _, _ = make_store(seed=7)
    results = assess(system, controls, store, AS_OF)
    for cid in ("GOV-02", "HITL-01", "REL-01", "SEC-02"):
        assert _result(results, cid).status == e.NOT_APPLICABLE, cid
    assert _result(results, "SEC-01").status == e.PASS


# ---- exceptions ---------------------------------------------------------------------


def test_exception_holds_a_gap_until_it_expires(system, controls, make_store):
    store, _, _ = make_store(seed=7, drift=2)
    ex = load_exceptions(EXCEPTIONS)
    held = _result(assess(system, controls, store, AS_OF, ex), "GOV-02")
    assert held.status == e.EXCEPTED
    f = held.findings[0]
    assert f.evidence["status_before_exception"] == e.FAIL
    assert f.evidence["exception"]["id"] == "EX-001"
    after = _result(
        assess(system, controls, store, datetime(2027, 1, 20, tzinfo=UTC), ex), "GOV-02"
    )
    assert after.status == e.FAIL
    assert after.findings[0].evidence["expired_exception"]["id"] == "EX-001"


def test_exception_only_matches_its_control_and_subject(system, controls, make_store):
    store, ds, _ = make_store(seed=7, adversarial=True)
    unapproved = next(p.run_id for p in ds.plan if p.scenario == g.UNAPPROVED)
    ex = [
        ControlException(
            id="EX-002",
            control="HITL-01",
            subject=unapproved,
            reason="refund reissued by hand after a payment outage",
            approved_by="Finance controller",
            expires="2027-01-01T00:00:00Z",
        )
    ]
    r = _result(assess(system, controls, store, AS_OF, ex), "HITL-01")
    statuses = {f.subject: f.status for f in r.findings}
    assert statuses[unapproved] == e.EXCEPTED
    assert sum(s == e.FAIL for s in statuses.values()) == 3
    assert r.status == e.FAIL  # one exception does not clear the control


def test_exception_needs_a_time_zone_and_unique_ids(tmp_path):
    bad = tmp_path / "ex.yaml"
    bad.write_text(
        "exceptions:\n  - {id: EX-001, control: GOV-02, subject: '*', reason: 'a long enough "
        "reason', approved_by: lead, expires: '2027-01-01T00:00:00'}\n"
    )
    with pytest.raises(ValueError, match="time zone"):
        load_exceptions(bad)


def test_as_of_without_zone_is_refused(system, controls, make_store, tmp_path):
    store, _, _ = make_store(seed=7)
    with FindingsLedger(tmp_path / "ws") as ledger, pytest.raises(ValueError, match="time zone"):
        run_assessment(system, controls, store, ledger, as_of="2026-12-21T00:00:00")


# ---- signed bundle ------------------------------------------------------------------


@pytest.fixture
def assessed_ws(system, controls, make_store, tmp_path):
    store, _, _ = make_store(seed=7, adversarial=True, drift=2)
    ws = tmp_path / "audit"
    with FindingsLedger(ws) as ledger:
        run_assessment(
            system, controls, store, ledger, "2026-12-21T00:00:00Z", load_exceptions(EXCEPTIONS)
        )
    return ws


def _signed(ws, key):
    with FindingsLedger(ws) as ledger:
        return bundle.sign(bundle.build_payload(ledger, bundle.pseudonym_secret(key)), key)


def test_bundle_signs_verifies_and_has_no_personal_names(assessed_ws):
    key = Ed25519PrivateKey.generate()
    signed = _signed(assessed_ws, key)
    check = bundle.verify(signed, key.public_key())
    assert check.ok and check.assessment_id == "asm-0001"
    text = json.dumps(signed)
    for name in ("Lena Brandt", "Tomas Reyes", "Dana Ortiz"):
        assert name not in text
    assert "finance lead" in text  # roles stay: the control checks roles
    with FindingsLedger(assessed_ws) as ledger:
        assert bundle.matches_ledger(signed["payload"], ledger).ok


def test_bundle_edit_wrong_key_and_ledger_mismatch_are_caught(assessed_ws):
    key = Ed25519PrivateKey.generate()
    signed = _signed(assessed_ws, key)
    edited = json.loads(json.dumps(signed))
    edited["payload"]["results"][2]["status"] = "PASS"
    assert bundle.verify(edited, key.public_key()).reason == (
        "signature does not match the bundle contents"
    )
    other = Ed25519PrivateKey.generate().public_key()
    assert not bundle.verify(signed, other).ok
    edited["payload"]["findings"][0]["reason"] = "changed"
    with FindingsLedger(assessed_ws) as ledger:
        assert not bundle.matches_ledger(edited["payload"], ledger).ok


def test_cli_keygen_bundle_verify_and_diff(assessed_ws, tmp_path, capsys):
    ws = str(assessed_ws)
    keys = tmp_path / "keys"
    assert main(["--workspace", ws, "keygen", "--out", str(keys)]) == 0
    assert oct((keys / "audit.key").stat().st_mode & 0o777) == "0o600"
    b1 = tmp_path / "b1.json"
    assert (
        main(["--workspace", ws, "bundle", "--key", str(keys / "audit.key"), "--out", str(b1)]) == 0
    )
    pub = str(keys / "audit.pub")
    assert (
        main(["--workspace", ws, "verify-bundle", str(b1), "--trusted-key", pub, "--with-ledger"])
        == 0
    )
    out = capsys.readouterr().out
    assert "signature valid" in out and "bundle matches the ledger" in out
    assert main(["--workspace", ws, "diff", str(b1), str(b1), "--fail-on-worse"]) == 0


def test_diff_flags_a_control_that_got_worse():
    before = {
        "assessment_id": "a1",
        "results": [{"control_id": "REL-01", "status": "PASS", "counts": {"PASS": 1}}],
    }
    after = {
        "assessment_id": "a2",
        "results": [{"control_id": "REL-01", "status": "STALE", "counts": {"STALE": 1}}],
    }
    text, worse = bundle.diff_markdown(before, after)
    assert worse and "| REL-01 | PASS | STALE | 0 → 1 | worse |" in text


def test_diff_missing_to_fail_is_worse():
    def one(status):
        return {
            "assessment_id": "a",
            "results": [{"control_id": "LOG-01", "status": status, "counts": {status: 1}}],
        }

    text, worse = bundle.diff_markdown(one("MISSING"), one("FAIL"))
    assert worse and "| LOG-01 | MISSING | FAIL | 1 → 1 | worse |" in text


# ---- scale --------------------------------------------------------------------------


def test_ten_thousand_spans_assess_in_seconds(system, controls, make_store):
    store, ds, _ = make_store(seed=11, runs=2800, adversarial=True)
    assert store.span_count() >= 10_000
    t0 = time.perf_counter()
    results = assess(system, controls, store, AS_OF)
    elapsed = time.perf_counter() - t0
    assert elapsed < 10, f"{elapsed:.1f}s for {store.span_count()} spans"
    hitl = _result(results, "HITL-01")
    assert sum(f.status == e.FAIL for f in hitl.findings) == 4


def test_generated_files_written(tmp_path):
    paths = g.write_dataset(g.generate(seed=7), tmp_path)
    assert sorted(p.name for p in paths.values()) == [
        "approvals.jsonl",
        "evals.json",
        "manifest.json",
        "spans.json",
    ]
    assert Path(paths["evals"]).exists()


def test_pseudonyms_are_keyed_not_a_plain_hash(assessed_ws):
    import hashlib

    key = Ed25519PrivateKey.generate()
    text = json.dumps(_signed(assessed_ws, key))
    assert "person:" in text
    plain = hashlib.sha256(b"Lena Brandt").hexdigest()
    assert plain[:12] not in text and plain[:16] not in text
    other = json.dumps(_signed(assessed_ws, Ed25519PrivateKey.generate()))
    assert other != text  # another issuer, other pseudonyms


def test_rel01_ignores_a_report_dated_after_as_of_and_compares_times(
    system, controls, make_store, tmp_path
):
    store, _, src = make_store(seed=7)
    future = tmp_path / "future.json"
    future.write_text(
        json.dumps(
            {
                "suite": "refund-triage-evals",
                "version": "3",
                "run_at": "2027-06-01T00:00:00+00:00",
                "cases": 40,
                "passed": 10,
            }
        )
    )
    store.ingest_evals(future)
    offset = tmp_path / "offset.json"
    # 2026-12-19T23:00-05:00 is 2026-12-20T04:00Z: newer than the generated report,
    # though it sorts earlier as text.
    offset.write_text(
        json.dumps(
            {
                "suite": "refund-triage-evals",
                "version": "3",
                "run_at": "2026-12-19T23:00:00-05:00",
                "cases": 40,
                "passed": 40,
            }
        )
    )
    store.ingest_evals(offset)
    r = _result(assess(system, controls, store, AS_OF), "REL-01")
    assert r.status == e.PASS
    assert r.findings[0].evidence["report"]["run_at"] == "2026-12-19T23:00:00-05:00"


def test_ledger_tie_checks_pseudonyms_too(assessed_ws):
    key = Ed25519PrivateKey.generate()
    signed = _signed(assessed_ws, key)

    def first_approver(f):
        for a in f.get("evidence", {}).get("approvals_considered", []):
            return a["approver"]
        return None

    payload = json.loads(json.dumps(signed["payload"]))
    target = next(a for a in map(first_approver, payload["findings"]) if a)
    target["name"] = "Lena Brandt"
    with FindingsLedger(assessed_ws) as ledger:
        assert bundle.matches_ledger(payload, ledger).reason.startswith("malformed pseudonym")
    payload = json.loads(json.dumps(signed["payload"]))
    target = next(a for a in map(first_approver, payload["findings"]) if a)
    target["name"] = "person:" + "0" * 16
    with FindingsLedger(assessed_ws) as ledger:
        assert bundle.matches_ledger(payload, ledger).reason == "pseudonyms are not one per person"


# ---- status rules and grill decisions -----------------------------------------------


def test_status_rules_live_in_one_place():
    from govaudit_agent import status as s

    assert s.worst([s.PASS, s.STALE, s.EXCEPTED]) == s.STALE
    assert s.worst([s.MISSING, s.FAIL]) == s.FAIL
    assert s.worst([]) == s.NOT_APPLICABLE
    assert s.is_worse(s.FAIL, s.MISSING) and not s.is_worse(s.NOT_APPLICABLE, s.PASS)
    assert {s.FAIL, s.MISSING, s.STALE} == s.GAPS
    assert s.STALE not in s.EXCEPTABLE
    assert s.export()["gaps"] == [s.FAIL, s.MISSING, s.STALE]
    with pytest.raises(ValueError):
        s.is_gap("SORT_OF")


def test_exception_does_not_hold_stale_evidence(system, controls, make_store):
    store, _, _ = make_store(seed=7)
    ex = [
        ControlException(
            id="EX-003",
            control="REL-01",
            subject="*",
            reason="eval rerun booked for next sprint",
            approved_by="Head of ML",
            expires="2027-06-01T00:00:00Z",
        )
    ]
    r = _result(assess(system, controls, store, datetime(2027, 2, 1, tzinfo=UTC), ex), "REL-01")
    assert r.status == e.STALE
    assert r.findings[0].evidence["exception_not_applied"]["id"] == "EX-003"


def test_exception_stops_at_the_exact_expiry_moment(system, controls, make_store):
    store, _, _ = make_store(seed=7, drift=2)
    ex = load_exceptions(EXCEPTIONS)
    expires = ex[0].expires
    just_before = _result(
        assess(system, controls, store, expires - timedelta(seconds=1), ex), "GOV-02"
    )
    at = _result(assess(system, controls, store, expires, ex), "GOV-02")
    assert just_before.status == e.EXCEPTED and at.status == e.FAIL
