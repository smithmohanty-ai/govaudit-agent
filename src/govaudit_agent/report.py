"""Markdown gap report, built only from ledger entries.

Because the report reads the ledger and nothing else, anyone holding the ledger can
rebuild it, and every line points back to an entry number and hash.
"""

from __future__ import annotations

import json
from typing import Any

from .brand import PRODUCT_NAME
from .ledger import FindingsLedger

ICON = {
    "PASS": "PASS",
    "FAIL": "**FAIL**",
    "MISSING": "**MISSING**",
    "STALE": "**STALE**",
    "EXCEPTED": "EXCEPTED",
    "NOT_APPLICABLE": "N/A",
}


def _short(h: str, n: int = 12) -> str:
    return _md(h[:n])


def _md(value: Any) -> str:
    """Evidence values come from traces and approval events, which an agent or a
    person can influence. Keep them on one line and unable to break out of a code
    span or a table cell."""
    text = " ".join(str(value).split())
    return text.replace("`", "'").replace("|", "/")


def _args(a: dict[str, Any]) -> str:
    return ", ".join(f"{_md(k)}={_md(v)}" for k, v in sorted(a.items()))


def _chain_hitl(e: dict[str, Any], body: dict[str, Any]) -> list[str]:
    ev = body["evidence"]
    pol = ev.get("policy", {})
    lines = [
        f"1. **System record** `{e['system']['path']}` sha256 `{_short(e['system']['digest'])}`: "
        f"gated tools {pol.get('gated_tools')}, approver roles {pol.get('approver_roles')}, "
        f"approval valid for {pol.get('max_age_minutes')} min.",
        f"2. **Run** `{_md(ev['run_id'])}`.",
    ]
    span = ev["action_span"]
    action = ev.get("action")
    if action:
        lines.append(
            f"3. **Action span** `{_md(span['span_id'])}` `{_md(span['name'])}` "
            f"started {_md(span['start'])}, "
            f"call `{_md(span['tool_call_id'])}`, arguments {_args(action['arguments'])}, "
            f"action digest `{_short(ev['action_digest'])}`."
        )
    else:
        lines.append(
            f"3. **Action span** `{_md(span['span_id'])}` `{_md(span['name'])}` has no arguments."
        )
    considered = ev.get("approvals_considered", [])
    if not considered:
        lines.append("4. **Approval**: none recorded for this run.")
    for a in considered:
        match = "matches" if a["action_digest"] == ev.get("action_digest") else "does not match"
        lines.append(
            f"4. **Approval** `{_md(a['approval_id'])}` by {_md(a['approver']['name'])} "
            f"({_md(a['approver']['role'])}) at {_md(a['approved_at'])}, "
            f"expires {_md(a['expires_at'])}, "
            f"approved {_args(a['approved_arguments'])}, digest `{_short(a['action_digest'])}` "
            f"({match} the action)."
        )
    return lines


def _chain_log(body: dict[str, Any]) -> list[str]:
    ev = body["evidence"]
    lines = []
    if "source" in ev:
        lines.append(
            f"1. **Source** '{_md(ev['source'])}' reports {_md(ev['reported_runs'])} runs for "
            f"{_md(ev['window'][0])} to {_md(ev['window'][1])}; "
            f"{_md(ev['ingested_runs'])} are in the evidence."
        )
    for rid in ev.get("missing_run_ids", []):
        lines.append(f"   - missing run `{_md(rid)}`")
    if "run_id" in ev:
        lines.append(f"1. **Run** `{_md(ev['run_id'])}`.")
    owner = ev.get("owner")
    if owner:
        lines.append(f"2. **Owner to chase**: {_md(owner['name'])}, {_md(owner['role'])}.")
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
        f"# Gap report: {_md(s['system']['name'])}",
        "",
        f"Assessment `{aid}` · evidence as of {_md(s['as_of'])} · {PRODUCT_NAME}",
        "",
        f"- System record `{_md(s['system']['path'])}` sha256 `{_md(s['system']['digest'])}`",
        f"- Evidence: {_md(s['evidence_counts']['runs'])} runs, "
        f"{_md(s['evidence_counts']['spans'])} spans, "
        f"{_md(s['evidence_counts']['approvals'])} approvals",
        f"- Findings hash `{c['findings_hash']}`",
        f"- Ledger entries {started['seq']} to {completed['seq']}, head hash `{completed['hash']}`",
        "",
        "## Controls",
        "",
        "| Control | Title | Severity | Status | Checked | Failing |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in c["results"]:
        bad = sum(r["counts"].get(k, 0) for k in ("FAIL", "MISSING", "STALE"))
        out.append(
            f"| {_md(r['control_id'])} | {_md(r['title'])} | {_md(r['severity'])} "
            f"| {ICON[r['status']]} "
            f"| {_md(r['checked'])} | {bad} |"
        )

    gaps = [f for f in findings if f["body"]["status"] in ("FAIL", "MISSING", "STALE")]
    out += ["", f"## Gaps ({len(gaps)})", ""]
    if not gaps:
        out.append("No gaps. Every applicable control passed on the evidence above.")
    for f in gaps:
        b = f["body"]
        out += [
            f"### {_md(b['control_id'])} {_md(b['status'])}: {_md(b['reason'])}",
            "",
            f"Subject `{_md(b['subject'])}` · ledger entry {f['seq']} "
            f"hash `{_short(f['hash'], 16)}`",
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

    excepted = [f for f in findings if f["body"]["status"] == "EXCEPTED"]
    if excepted:
        out += [f"## Excepted ({len(excepted)})", ""]
        for f in excepted:
            b = f["body"]
            ex = b["evidence"].get("exception", {})
            out.append(
                f"- {_md(b['control_id'])} `{_md(b['subject'][:16])}`: "
                f"{_md(b['evidence'].get('status_before_exception', ''))} "
                f"held as {_md(ex.get('id', ''))} by {_md(ex.get('approved_by', ''))} "
                f"until {_md(ex.get('expires', ''))}"
            )
        out.append("")

    passes = [f for f in findings if f["body"]["status"] == "PASS"]
    out += ["## Passing evidence", ""]
    by_control: dict[str, int] = {}
    for f in passes:
        by_control[f["body"]["control_id"]] = by_control.get(f["body"]["control_id"], 0) + 1
    for cid, n in sorted(by_control.items()):
        out.append(f"- {_md(cid)}: {n} finding(s) passed")
    out += [
        "",
        "## Framework mappings (draft, not reviewed)",
        "",
        "| Control | Framework | Reference |",
        "| --- | --- | --- |",
    ]
    for cid, maps in s["frameworks"].items():
        for m in maps:
            out.append(
                f"| {_md(cid)} | {_md(m['framework'])} | {_md(m['ref'])} ({_md(m['status'])}) |"
            )
    out += [
        "",
        f"Check this report's source: `govaudit verify` walks ledger entries 1 to "
        f"{completed['seq']} and confirms the head hash above.",
        "",
    ]
    return "\n".join(out)
