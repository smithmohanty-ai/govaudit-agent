"""Read-only web view API (phase 2): bundle content, request guards, tamper reporting."""

import http.client
import json
import sqlite3
import threading
from pathlib import Path

import pytest

from govaudit_agent.api import bundle, make_server
from govaudit_agent.cli import main
from govaudit_agent.ledger import FindingsLedger
from govaudit_agent.report import build_report

ROOT = Path(__file__).parent.parent
SYSTEM = ROOT / "examples" / "refund-agent" / "system.yaml"
CONTROLS = ROOT / "controls"


@pytest.fixture
def workspace(tmp_path):
    ws = tmp_path / "ws"
    data = tmp_path / "data"
    assert main(["--workspace", str(ws), "generate", "--adversarial", "--out", str(data)]) == 0
    assert main(["--workspace", str(ws), "ingest", str(data)]) == 0
    args = ["--system", str(SYSTEM), "--controls", str(CONTROLS), "--as-of", "2026-12-20T16:00:00Z"]
    assert main(["--workspace", str(ws), "assess", *args]) == 0
    return ws


@pytest.fixture
def server(workspace):
    srv = make_server(workspace, port=0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _get(srv, path, headers=None, method="GET"):
    port = srv.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    h = {"Host": f"127.0.0.1:{port}"} | (headers or {})
    conn.request(method, path, headers=h)
    resp = conn.getresponse()
    body = resp.read()
    conn.close()
    return resp.status, body


def test_bundle_holds_the_seeded_runs_controls_and_findings(workspace):
    b = bundle(workspace)
    assert b["assessment"]["id"] == "asm-0001"
    assert len(b["runs"]) == 25
    assert [c["control_id"] for c in b["controls"]][:4] == ["GOV-01", "GOV-02", "HITL-01", "LOG-01"]
    hitl = next(c for c in b["controls"] if c["control_id"] == "HITL-01")
    assert hitl["status"] == "FAIL" and hitl["counts"] == {"FAIL": 4, "PASS": 17}
    assert hitl["frameworks"], "framework mappings travel with the control"
    assert b["integrity"]["ok"] is True
    assert b["integrity"]["head_seq"] == b["assessment"]["last_seq"]


def test_a3_03_unapproved_payment_has_no_approval_in_its_chain(workspace):
    b = bundle(workspace)
    f = next(f for f in b["findings"] if f["reason"] == "no approval for action")
    assert f["status"] == "FAIL"
    assert f["evidence"]["approvals_considered"] == []
    assert f["evidence"]["run_id"] in {r["run_id"] for r in b["runs"]}


def test_a3_04_to_a3_06_reasons_match_the_cli_report_word_for_word(workspace):
    b = bundle(workspace)
    with FindingsLedger(workspace) as ledger:
        report = build_report(ledger)
    gaps = [f for f in b["findings"] if f["status"] in ("FAIL", "MISSING")]
    reasons = {f["reason"] for f in gaps}
    assert {"action digest mismatch", "approval after action", "approval expired"} <= reasons
    for f in gaps:
        assert f"### {f['control_id']} {f['status']}: {f['reason']}" in report
        assert f"ledger entry {f['seq']} hash `{f['hash'][:16]}`" in report


def test_a3_17_tampered_entry_number_reaches_the_bundle(workspace):
    db = sqlite3.connect(workspace / "findings.db")
    db.execute("DROP TRIGGER entries_no_update")
    seq, body = db.execute(
        "SELECT seq, body FROM entries WHERE body LIKE '%no approval for action%'"
    ).fetchone()
    db.execute("UPDATE entries SET body = ? WHERE seq = ?", (body.replace('"FAIL"', '"PASS"'), seq))
    db.commit()
    db.close()
    b = bundle(workspace)
    assert b["integrity"]["ok"] is False
    assert b["integrity"]["first_bad_seq"] == seq
    assert "does not match its hash" in b["integrity"]["reason"]


def test_empty_workspace_gives_an_empty_bundle(tmp_path):
    b = bundle(tmp_path / "nothing-here")
    assert b["assessment"] is None and b["integrity"] is None and b["findings"] == []


def test_bundle_does_not_write_to_the_ledger(workspace):
    before = (workspace / "findings.db").read_bytes(), (workspace / "ledger.head").read_text()
    bundle(workspace)
    after = (workspace / "findings.db").read_bytes(), (workspace / "ledger.head").read_text()
    assert before == after


def test_api_serves_the_bundle_to_its_own_origin(server):
    port = server.server_address[1]
    status, body = _get(server, "/api/bundle", {"Origin": f"http://127.0.0.1:{port}"})
    assert status == 200
    assert json.loads(body)["assessment"]["id"] == "asm-0001"


def test_api_refuses_another_origin(server):
    status, body = _get(server, "/api/bundle", {"Origin": "http://evil.example"})
    assert status == 403 and b"origin" in body


def test_api_refuses_a_cross_site_fetch(server):
    status, _ = _get(server, "/api/bundle", {"Sec-Fetch-Site": "cross-site"})
    assert status == 403


def test_api_refuses_another_host_header(server):
    status, body = _get(server, "/api/bundle", {"Host": "attacker.example:80"})
    assert status == 403 and b"host" in body


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE"])
def test_api_is_read_only(server, method):
    status, _ = _get(server, "/api/bundle", method=method)
    assert status == 405


def test_static_path_cannot_leave_the_build_folder(workspace, tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<p>ok</p>")
    (tmp_path / "secret.txt").write_text("no")
    srv = make_server(workspace, port=0, static_dir=dist)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        assert _get(srv, "/")[0] == 200
        assert _get(srv, "/../secret.txt")[0] == 404
        assert _get(srv, "/%2e%2e/secret.txt")[0] == 404
    finally:
        srv.shutdown()
        srv.server_close()


def test_export_ui_writes_the_same_bundle(workspace, tmp_path):
    out = tmp_path / "bundle.json"
    assert main(["--workspace", str(workspace), "export-ui", "--out", str(out)]) == 0
    assert json.loads(out.read_text()) == json.loads(json.dumps(bundle(workspace)))
