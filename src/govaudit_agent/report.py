"""Markdown gap report, built only from ledger entries.

Because the report reads the ledger and nothing else, anyone holding the ledger can
rebuild it, and every line points back to an entry number and hash.
"""

from __future__ import annotations

import json
from typing import Any

from .brand import PRODUCT_NAME
from .ledger import FindingsLedger

ICON = {"PASS": "PASS", "FAIL": "**FAIL**", "MISSING": "**MISSING**", "NOT_APPLICABLE": "N/A"}


def _short(h: str, n: int = 12) -> str:
    return h[:n]


def _args(a: dict[str, Any]) -> str:
    return ", ".join(f"{k}={v}" for k, v in sorted(a.items()))


def _chain_hitl(e: dict[str, Any], body: dict[str, Any]) -> list[str]:
    ev = body["evidence"]
    pol = ev.get("policy", {})
    lines = [
        f"1. **System record** `{e['system']['path']}` sha256 `{_short(e['system']['digest'])}`: "
        f"gated tools {pol.get('gated_tools')}, approver roles {pol.get('approver_roles')}, "
        f"approval valid for {pol.get('max_age_minutes')} min.",
        f"2. **Run** `{ev['run_id']}`.",
    ]
    span = ev["action_span"]
    action = ev.get("action")
    if action:
        lines.append(
            f"3. **Action span** `{span['span_id']}` `{span['name']}` started {span['start']}, "
            f"call `{span['tool_call_id']}`, arguments {_args(action['arguments'])}, "
            f"action digest `{_short(ev['action_digest'])}`."
        )
    else:
        lines.append(f"3. **Action span** `{span['span_id']}` `{span['name']}` has no arguments.")
    considered = ev.get("approvals_considered", [])
    if not considered:
        lines.append("4. **Approval**: none recorded for this run.")
    for a in considered:
        match = "matches" if a["action_digest"] == ev.get("action_digest") else "does not match"
        lines.append(
            f"4. **Approval** `{a['approval_id']}` by {a['approver']['name']} "
            f"({a['approver']['role']}) at {a['approved_at']}, expires {a['expires_at']}, "
            f"approved {_args(a['approved_arguments'])}, digest `{_short(a['action_digest'])}` "
            f"({match} the action)."
        )
    return lines


def _chain_log(body: dict[str, Any]) -> list[str]:
    ev = body["evidence"]
    lines = []
    if "source" in ev:
        lines.append(
            f"1. **Source** '{ev['source']}' reports {ev['reported_runs']} runs for "
            f"{ev['window'][0]} to {ev['window'][1]}; {ev['ingested_runs']} are in the evidence."
        )
    for rid in ev.get("missing_run_ids", []):
        lines.append(f"   - missing run `{rid}`")
    if "run_id" in ev:
        lines.append(f"1. **Run** `{ev['run_id']}`.")
    owner = ev.get("owner")
    if owner:
        lines.append(f"2. **Owner to chase**: {owner['name']}, {owner['role']}.")
    return lines


def build_report(ledger: FindingsLedger, assessment_id: str | None = None) -> str:
    aid = assessment_id or ledger.latest_assessment_id()
    if aid is None:
        raise ValueError("no completed assessment in the ledger; run assess first")
    entries = ledger.entries(aid)
    started = next(e for e in entries if e["kind"] == "assessment_started")
    completed = next(e for e in entries if e["kind"] == "assessment_completed")
    findings = [e for e in entries if e["kind"] == "finding"]
    s = started["body"]
    c = completed["body"]

    out = [
        f"# Gap report: {s['system']['name']}",
        "",
        f"Assessment `{aid}` · evidence as of {s['as_of']} · {PRODUCT_NAME}",
        "",
        f"- System record `{s['system']['path']}` sha256 `{s['system']['digest']}`",
        f"- Evidence: {s['evidence_counts']['runs']} runs, {s['evidence_counts']['spans']} spans, "
        f"{s['evidence_counts']['approvals']} approvals",
        f"- Findings hash `{c['findings_hash']}`",
        f"- Ledger entries {started['seq']} to {completed['seq']}, head hash `{completed['hash']}`",
        "",
        "## Controls",
        "",
        "| Control | Title | Severity | Status | Checked | Failing |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in c["results"]:
        bad = r["counts"].get("FAIL", 0) + r["counts"].get("MISSING", 0)
        out.append(
            f"| {r['control_id']} | {r['title']} | {r['severity']} | {ICON[r['status']]} "
            f"| {r['checked']} | {bad} |"
        )

    gaps = [f for f in findings if f["body"]["status"] in ("FAIL", "MISSING")]
    out += ["", f"## Gaps ({len(gaps)})", ""]
    if not gaps:
        out.append("No gaps. Every applicable control passed on the evidence above.")
    for f in gaps:
        b = f["body"]
        out += [
            f"### {b['control_id']} {b['status']}: {b['reason']}",
            "",
            f"Subject `{b['subject']}` · ledger entry {f['seq']} hash `{_short(f['hash'], 16)}`",
            "",
            "Evidence chain:",
            "",
        ]
        if b["control_id"].startswith("HITL"):
            out += _chain_hitl(s, b)
        elif b["control_id"].startswith("LOG"):
            out += _chain_log(b)
        else:
            out.append("```json\n" + json.dumps(b["evidence"], indent=2, sort_keys=True) + "\n```")
        out.append("")

    passes = [f for f in findings if f["body"]["status"] == "PASS"]
    out += ["## Passing evidence", ""]
    by_control: dict[str, int] = {}
    for f in passes:
        by_control[f["body"]["control_id"]] = by_control.get(f["body"]["control_id"], 0) + 1
    for cid, n in sorted(by_control.items()):
        out.append(f"- {cid}: {n} finding(s) passed")
    out += [
        "",
        "## Framework mappings (draft, not reviewed)",
        "",
        "| Control | Framework | Reference |",
        "| --- | --- | --- |",
    ]
    for cid, maps in s["frameworks"].items():
        for m in maps:
            out.append(f"| {cid} | {m['framework']} | {m['ref']} ({m['status']}) |")
    out += [
        "",
        f"Check this report's source: `govaudit verify` walks ledger entries 1 to "
        f"{completed['seq']} and confirms the head hash above.",
        "",
    ]
    return "\n".join(out)
