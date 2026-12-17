"""Rule engine: runs each control's check against the evidence store.

A rule returns findings. Each finding names its subject (the system or one run), a
status, a plain reason, and the evidence it used, so a report can show the full chain.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from .controls import LoadedControl
from .evidence import EvidenceStore
from .hashing import action_digest, canonical_json, sha256_hex
from .system import LoadedSystem

PASS, FAIL, MISSING, NOT_APPLICABLE = "PASS", "FAIL", "MISSING", "NOT_APPLICABLE"

# Reasons are fixed strings so tests, reports and dashboards can match on them.
NO_APPROVAL = "no approval for action"
DIGEST_MISMATCH = "action digest mismatch"
ROLE_NOT_ALLOWED = "approver role not allowed"
AFTER_ACTION = "approval after action"
EXPIRED = "approval expired"
REVOKED = "approval revoked before action"
ALREADY_USED = "approval already used by an earlier action"
NO_ARGUMENTS = "action arguments missing from span"
BAD_ARGUMENTS = "action arguments in span are not a JSON object"


@dataclass
class Finding:
    control_id: str
    status: str
    subject: str
    reason: str
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class ControlResult:
    control_id: str
    control_version: str
    control_digest: str
    title: str
    severity: str
    rule: str
    status: str
    checked: int
    findings: list[Finding]


def _iso_ns(ns: int) -> str:
    t = datetime.fromtimestamp(ns // 1_000_000_000, tz=UTC) + timedelta(
        microseconds=(ns % 1_000_000_000) // 1_000
    )
    return t.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _span_ref(s: dict[str, Any]) -> dict[str, Any]:
    return {
        "span_id": s["span_id"],
        "name": s["name"],
        "start": _iso_ns(s["start_ns"]),
        "tool_call_id": s["attributes"].get("gen_ai.tool.call.id"),
    }


# ---- rules -----------------------------------------------------------------------


def rule_system_record_complete(
    lc: LoadedControl, system: LoadedSystem, store: EvidenceStore
) -> list[Finding]:
    rec = system.record
    missing = []
    if lc.control.check.params.get("require_eval_version") and not rec.versions.eval.version:
        missing.append("eval version")
    status = FAIL if missing else PASS
    reason = f"missing: {', '.join(missing)}" if missing else "system registered"
    return [
        Finding(
            control_id=lc.control.id,
            status=status,
            subject=rec.id,
            reason=reason,
            evidence={
                "system_record": system.path,
                "system_digest": system.digest,
                "owner": rec.owner.model_dump(),
                "risk_tier": rec.risk_tier,
                "versions": rec.versions.model_dump(),
            },
        )
    ]


def _judge_action(
    call: dict[str, Any],
    approvals: list[dict[str, Any]],
    system: LoadedSystem,
    used: set[str],
) -> tuple[str, str, dict[str, Any]]:
    """Judge one gated action. Each approval authorises one action only: ids in
    `used` were already spent on an earlier action and are skipped."""
    policy = system.record.approval_policy
    assert policy is not None
    tool = call["tool_name"]
    raw_args = call["attributes"].get("gen_ai.tool.call.arguments")
    evidence: dict[str, Any] = {"run_id": call["trace_id"], "action_span": _span_ref(call)}
    if raw_args is None:
        return FAIL, NO_ARGUMENTS, evidence
    try:
        args = json.loads(raw_args)
    except (TypeError, ValueError):
        args = None
    if not isinstance(args, dict):
        return FAIL, BAD_ARGUMENTS, evidence
    digest = action_digest(tool, args)
    evidence |= {"action": {"tool": tool, "arguments": args}, "action_digest": digest}
    evidence["approvals_considered"] = [
        {
            "approval_id": a["approval_id"],
            "approver": {"name": a["approver_name"], "role": a["approver_role"]},
            "approved_arguments": a["arguments"],
            "action_digest": a["action_digest"],
            "approved_at": a["approved_at"],
            "expires_at": a["expires_at"],
        }
        for a in approvals
    ]

    approved = [a for a in approvals if a["decision"] == "approved" and a["tool"] == tool]
    if not approved:
        return FAIL, NO_APPROVAL, evidence
    same_action = [a for a in approved if a["action_digest"] == digest]
    if not same_action:
        return FAIL, DIGEST_MISMATCH, evidence
    allowed = [a for a in same_action if a["approver_role"] in policy.approver_roles]
    if not allowed:
        return FAIL, ROLE_NOT_ALLOWED, evidence

    max_age = timedelta(minutes=policy.max_age_minutes)
    before = []
    unspent = [a for a in allowed if a["approval_id"] not in used]
    if not unspent:
        return FAIL, ALREADY_USED, evidence
    action_at = datetime.fromtimestamp(call["start_ns"] / 1e9, tz=UTC)
    # A denial or revocation for the same action, recorded after an approval and
    # before the action, cancels that approval.
    cancels = [
        _parse_iso(d["approved_at"])
        for d in approvals
        if d["decision"] != "approved" and d["action_digest"] == digest
    ]
    live = [
        a for a in unspent if not any(_parse_iso(a["approved_at"]) < t < action_at for t in cancels)
    ]
    if not live:
        return FAIL, REVOKED, evidence
    for a in live:
        approved_at = _parse_iso(a["approved_at"])
        if approved_at >= action_at:
            continue
        before.append(a)
        valid_until = min(_parse_iso(a["expires_at"]), approved_at + max_age)
        if action_at <= valid_until:
            used.add(a["approval_id"])
            evidence["approval_used"] = a["approval_id"]
            evidence["seconds_before_action"] = round((action_at - approved_at).total_seconds())
            return PASS, "approved before action", evidence
    return FAIL, (EXPIRED if before else AFTER_ACTION), evidence


def rule_approval_before_action(
    lc: LoadedControl, system: LoadedSystem, store: EvidenceStore
) -> list[Finding]:
    policy = system.record.approval_policy
    if policy is None:
        return [Finding(lc.control.id, NOT_APPLICABLE, system.record.id, "no approval policy")]
    findings = []
    used: set[str] = set()  # tool_calls() is ordered by start time
    for call in store.tool_calls(policy.gated_tools):
        status, reason, evidence = _judge_action(
            call, store.approvals_for_run(call["trace_id"]), system, used
        )
        evidence["policy"] = policy.model_dump()
        evidence["system_digest"] = system.digest
        findings.append(Finding(lc.control.id, status, call["trace_id"], reason, evidence))
    if not findings:
        findings.append(
            Finding(lc.control.id, PASS, system.record.id, "no gated actions in the evidence")
        )
    return findings


def rule_log_coverage(
    lc: LoadedControl, system: LoadedSystem, store: EvidenceStore
) -> list[Finding]:
    root_op = lc.control.check.params.get("root_operation", "invoke_agent")
    sources = store.sources()
    owner = system.record.owner.model_dump()
    if not sources:
        return [
            Finding(
                lc.control.id, MISSING, system.record.id, "no source manifest", {"owner": owner}
            )
        ]
    ingested = store.run_ids()
    findings = []
    for src in sources:
        expected = src["run_ids"]
        missing = [r for r in expected if r not in ingested]
        evidence = {
            "source": src["name"],
            "reported_runs": src["run_count"],
            "ingested_runs": len([r for r in expected if r in ingested]),
            "window": [src["window_start"], src["window_end"]],
            "owner": owner,
        }
        if missing:
            evidence["missing_run_ids"] = missing
            reason = f"{len(missing)} of {src['run_count']} reported runs not in evidence"
            findings.append(Finding(lc.control.id, MISSING, src["name"], reason, evidence))
        else:
            reason = f"{src['run_count']} of {src['run_count']} reported runs present"
            findings.append(Finding(lc.control.id, PASS, src["name"], reason, evidence))
        for run_id in expected:
            if run_id in ingested and not any(
                s["operation"] == root_op and s["parent_span_id"] is None
                for s in store.spans_for_run(run_id)
            ):
                findings.append(
                    Finding(
                        lc.control.id,
                        FAIL,
                        run_id,
                        f"run has no root {root_op} span",
                        {"run_id": run_id, "owner": owner},
                    )
                )
    return findings


RULES: dict[str, Callable[[LoadedControl, LoadedSystem, EvidenceStore], list[Finding]]] = {
    "system_record_complete": rule_system_record_complete,
    "approval_before_action": rule_approval_before_action,
    "log_coverage": rule_log_coverage,
}


def _rollup(findings: list[Finding]) -> str:
    statuses = {f.status for f in findings}
    for s in (FAIL, MISSING, PASS):
        if s in statuses:
            return s
    return NOT_APPLICABLE


def assess(
    system: LoadedSystem, controls: list[LoadedControl], store: EvidenceStore
) -> list[ControlResult]:
    results = []
    for lc in controls:
        c = lc.control
        if system.record.risk_tier not in c.applies_to_risk_tiers:
            findings = [Finding(c.id, NOT_APPLICABLE, system.record.id, "risk tier out of scope")]
        else:
            findings = RULES[c.check.rule](lc, system, store)
        results.append(
            ControlResult(
                control_id=c.id,
                control_version=c.version,
                control_digest=lc.digest,
                title=c.title,
                severity=c.severity,
                rule=c.check.rule,
                status=_rollup(findings),
                checked=len(findings),
                findings=findings,
            )
        )
    return results


def findings_hash(results: list[ControlResult]) -> str:
    """One hash over every finding, for reproducing an assessment exactly."""
    return sha256_hex(canonical_json([asdict(r) for r in results]))
