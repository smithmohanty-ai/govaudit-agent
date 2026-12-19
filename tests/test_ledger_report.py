"""Findings ledger and gap report. A3-17 and A3-18 are the tamper cases."""

import sqlite3

import pytest

from govaudit_agent.assessment import run_assessment
from govaudit_agent.cli import main
from govaudit_agent.ledger import FindingsLedger
from govaudit_agent.report import build_report


@pytest.fixture
def assessed(tmp_path, system, controls, make_store):
    store, ds, _ = make_store(seed=7)
    ws = tmp_path / "ledger"
    with FindingsLedger(ws) as ledger:
        run = run_assessment(system, controls, store, ledger, as_of="2026-12-20T16:00:00Z")
    return ws, run, ds


def _raw(ws):
    """Open the database without the append-only guard, as an attacker with file access would."""
    db = sqlite3.connect(ws / "findings.db")
    db.execute("DROP TRIGGER entries_no_update")
    db.execute("DROP TRIGGER entries_no_delete")
    return db


def test_untouched_ledger_verifies(assessed):
    ws, run, _ = assessed
    with FindingsLedger(ws) as ledger:
        v = ledger.verify()
    assert v.ok and v.head_seq == run.head_seq and v.head_hash == run.head_hash


def test_triggers_refuse_update_and_delete(assessed):
    ws, _, _ = assessed
    db = sqlite3.connect(ws / "findings.db")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE entries SET body = '{}' WHERE seq = 2")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("DELETE FROM entries WHERE seq = 2")


def test_a3_17_one_byte_edit_is_caught_at_that_entry(assessed):
    ws, _, _ = assessed
    db = _raw(ws)
    seq, body = db.execute(
        "SELECT seq, body FROM entries WHERE body LIKE '%no approval for action%' "
        "AND kind = 'finding' ORDER BY seq LIMIT 1"
    ).fetchone()
    db.execute("UPDATE entries SET body = ? WHERE seq = ?", (body.replace("FAIL", "PASS", 1), seq))
    db.commit()
    with FindingsLedger(ws) as ledger:
        v = ledger.verify()
    assert not v.ok and v.first_bad_seq == seq and "does not match its hash" in v.reason


def test_a3_18_deleted_middle_entry_is_caught(assessed):
    ws, _, _ = assessed
    db = _raw(ws)
    db.execute("DELETE FROM entries WHERE seq = 12")
    db.commit()
    with FindingsLedger(ws) as ledger:
        v = ledger.verify()
    assert not v.ok and v.first_bad_seq == 12 and "missing" in v.reason


def test_a3_18_cut_tail_is_caught(assessed):
    ws, run, _ = assessed
    db = _raw(ws)
    db.execute("DELETE FROM entries WHERE seq > ?", (run.head_seq - 5,))
    db.commit()
    with FindingsLedger(ws) as ledger:
        v = ledger.verify()
    assert not v.ok and "cut from the end" in v.reason


def test_findings_hash_is_reproducible(tmp_path, system, controls, make_store):
    hashes = []
    for i in range(2):
        store, _, _ = make_store(seed=7)
        with FindingsLedger(tmp_path / f"l{i}") as ledger:
            hashes.append(run_assessment(system, controls, store, ledger).findings_hash)
    assert hashes[0] == hashes[1]


def test_report_shows_unapproved_payment_with_chain(assessed):
    ws, run, ds = assessed
    unapproved = next(p.run_id for p in ds.plan if p.scenario == "unapproved_refund")
    with FindingsLedger(ws) as ledger:
        text = build_report(ledger)
    assert "| HITL-01 |" in text and "**FAIL**" in text
    assert "### HITL-01 FAIL: no approval for action" in text
    assert f"**Run** `{unapproved}`" in text
    assert "**Approval**: none recorded for this run." in text
    assert run.head_hash in text


def test_cli_end_to_end(tmp_path, capsys):
    ws = str(tmp_path / "ws")
    data = str(tmp_path / "data")
    assert main(["generate", "--adversarial", "--out", data]) == 0
    assert main(["--workspace", ws, "ingest", data]) == 0
    assert main(["--workspace", ws, "assess", "--fail-on-critical"]) == 2
    assert main(["--workspace", ws, "report"]) == 0
    assert main(["--workspace", ws, "verify"]) == 0
    out = capsys.readouterr().out
    assert "no approval for action" in out and "Integrity PASS" in out


def test_report_escapes_untrusted_values():
    from govaudit_agent.report import _md

    assert _md("a`b|c\n## fake heading") == "a'b/c ## fake heading"
