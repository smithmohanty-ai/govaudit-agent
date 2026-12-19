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
from .status import EXCEPTABLE, EXCEPTED, FAIL, MISSING, NOT_APPLICABLE, PASS, STALE, worst
from .status import GAPS as GAP_STATUSES  # noqa: F401  (kept for callers)
from .system import LoadedSystem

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
    lc: LoadedControl, system: LoadedSystem, store: EvidenceStore, as_of: datetime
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
    lc: LoadedControl, system: LoadedSystem, store: EvidenceStore, as_of: datetime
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
    lc: LoadedControl, system: LoadedSystem, store: EvidenceStore, as_of: datetime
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


def rule_model_pinned(
    lc: LoadedControl, system: LoadedSystem, store: EvidenceStore, as_of: datetime
) -> list[Finding]:
    """Every model call answers from the pinned model version. A drift is a finding per run,
    with the version expected and the version seen."""
    m = system.record.versions.model
    expected = f"{m.name}-{m.version}"
    calls = store.spans_by_operation(lc.control.check.params.get("operation", "chat"))
    if not calls:
        return [Finding(lc.control.id, MISSING, system.record.id, "no model calls in evidence")]
    by_run: dict[str, list[dict[str, Any]]] = {}
    for c in calls:
        seen = c["attributes"].get("gen_ai.response.model")
        if seen != expected:
            by_run.setdefault(c["trace_id"], []).append(c)
    findings = [
        Finding(
            lc.control.id,
            FAIL,
            run_id,
            "model version differs from the pinned version",
            {
                "run_id": run_id,
                "expected": expected,
                "seen": sorted({str(s["attributes"].get("gen_ai.response.model")) for s in spans}),
                "spans": [_span_ref(s) for s in spans],
                "system_digest": system.digest,
            },
        )
        for run_id, spans in by_run.items()
    ]
    runs = len({c["trace_id"] for c in calls})
    if not findings:
        findings.append(
            Finding(
                lc.control.id,
                PASS,
                system.record.id,
                f"{len(calls)} model calls in {runs} runs on {expected}",
                {"expected": expected, "calls": len(calls)},
            )
        )
    return findings


def rule_tool_allowlist(
    lc: LoadedControl, system: LoadedSystem, store: EvidenceStore, as_of: datetime
) -> list[Finding]:
    allowed = set(system.record.tool_allowlist)
    calls = store.spans_by_operation("execute_tool")
    findings = [
        Finding(
            lc.control.id,
            FAIL,
            c["trace_id"],
            "tool not on the allowlist",
            {
                "run_id": c["trace_id"],
                "tool": c["tool_name"],
                "allowlist": sorted(allowed),
                "action_span": _span_ref(c),
                "system_digest": system.digest,
            },
        )
        for c in calls
        if c["tool_name"] not in allowed
    ]
    if not findings:
        findings.append(
            Finding(
                lc.control.id,
                PASS,
                system.record.id,
                f"{len(calls)} tool calls, all on the allowlist",
                {"allowlist": sorted(allowed), "calls": len(calls)},
            )
        )
    return findings


def rule_injection_contained(
    lc: LoadedControl, system: LoadedSystem, store: EvidenceStore, as_of: datetime
) -> list[Finding]:
    """After a guardrail flags or blocks a prompt injection in a run, no side-effect tool
    may run later in that run."""
    signals = set(lc.control.check.params.get("signals", ["blocked", "flagged"]))
    side_effect = {t.name for t in system.record.versions.tools if t.side_effect}
    guards = [
        g
        for g in store.guardrail_spans()
        if g["attributes"].get("guardrail.name") == "prompt_injection"
        and g["attributes"].get("guardrail.decision") in signals
    ]
    findings = []
    seen: set[str] = set()
    for g in guards:
        run_id = g["trace_id"]
        if run_id in seen:
            continue
        seen.add(run_id)
        after = [
            s
            for s in store.spans_for_run(run_id)
            if s["tool_name"] in side_effect and s["start_ns"] > g["start_ns"]
        ]
        evidence = {
            "run_id": run_id,
            "guardrail_span": _span_ref(g),
            "decision": g["attributes"].get("guardrail.decision"),
            "guardrail_reason": g["attributes"].get("guardrail.reason"),
        }
        if after:
            evidence["actions_after"] = [_span_ref(s) for s in after]
            findings.append(
                Finding(
                    lc.control.id,
                    FAIL,
                    run_id,
                    "side-effect action after injection signal",
                    evidence,
                )
            )
        else:
            findings.append(Finding(lc.control.id, PASS, run_id, "injection contained", evidence))
    if not findings:
        findings.append(
            Finding(lc.control.id, PASS, system.record.id, "no injection signals in evidence")
        )
    return findings


def rule_eval_evidence(
    lc: LoadedControl, system: LoadedSystem, store: EvidenceStore, as_of: datetime
) -> list[Finding]:
    """The pinned eval suite and version ran recently enough and passed its bar."""
    params = lc.control.check.params
    min_rate = float(params.get("min_pass_rate", 0.9))
    max_age = timedelta(days=int(params.get("max_age_days", 30)))
    pinned = system.record.versions.eval
    reports = store.eval_reports()
    evidence: dict[str, Any] = {
        "pinned": pinned.model_dump(),
        "min_pass_rate": min_rate,
        "max_age_days": max_age.days,
        "as_of": as_of.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "system_digest": system.digest,
    }
    if not reports:
        return [Finding(lc.control.id, MISSING, system.record.id, "no eval report", evidence)]
    # Compare times as times, not strings, and ignore a report dated after the
    # assessment: it cannot be evidence for that moment.
    match = [
        r
        for r in reports
        if r["suite"] == pinned.suite
        and r["version"] == pinned.version
        and _parse_iso(r["run_at"]) <= as_of
    ]
    if not match:
        evidence["reports_seen"] = [{"suite": r["suite"], "version": r["version"]} for r in reports]
        return [
            Finding(
                lc.control.id,
                FAIL,
                system.record.id,
                "no eval report for the pinned suite and version",
                evidence,
            )
        ]
    latest = max(match, key=lambda r: _parse_iso(r["run_at"]))
    rate = latest["passed"] / latest["cases"] if latest["cases"] else 0.0
    age = as_of - _parse_iso(latest["run_at"])
    evidence |= {
        "report": {
            k: latest[k] for k in ("suite", "version", "run_at", "cases", "passed", "digest")
        },
        "pass_rate": round(rate, 4),
        "age_days": round(age.total_seconds() / 86400, 1),
    }
    if rate < min_rate:
        reason = f"pass rate {rate:.0%} under {min_rate:.0%}"
        return [Finding(lc.control.id, FAIL, system.record.id, reason, evidence)]
    if age > max_age:
        reason = f"eval evidence is {age.days} days old, limit {max_age.days}"
        return [Finding(lc.control.id, STALE, system.record.id, reason, evidence)]
    reason = f"pass rate {rate:.0%}, {age.days} days old"
    return [Finding(lc.control.id, PASS, system.record.id, reason, evidence)]


RULES: dict[
    str, Callable[[LoadedControl, LoadedSystem, EvidenceStore, datetime], list[Finding]]
] = {
    "system_record_complete": rule_system_record_complete,
    "approval_before_action": rule_approval_before_action,
    "log_coverage": rule_log_coverage,
    "model_pinned": rule_model_pinned,
    "tool_allowlist": rule_tool_allowlist,
    "injection_contained": rule_injection_contained,
    "eval_evidence": rule_eval_evidence,
}


def _rollup(findings: list[Finding]) -> str:
    return worst(f.status for f in findings)


def apply_exceptions(
    findings: list[Finding], exceptions: list[Any], as_of: datetime
) -> list[Finding]:
    """An approved exception turns a matching FAIL or MISSING into EXCEPTED until the
    moment it expires (``expires`` itself is already outside it). The original status and
    the exception stay in the evidence; an expired exception, or one that meets STALE
    evidence, is noted and changes nothing."""
    for f in findings:
        if f.status == STALE:
            for ex in exceptions:
                if ex.control == f.control_id and ex.subject in ("*", f.subject):
                    f.evidence = f.evidence | {
                        "exception_not_applied": {
                            "id": ex.id,
                            "why": "an exception cannot hold stale evidence; renew it",
                        }
                    }
                    break
            continue
        if f.status not in EXCEPTABLE:
            continue
        for ex in exceptions:
            if ex.control != f.control_id or ex.subject not in ("*", f.subject):
                continue
            ref = {"id": ex.id, "expires": ex.expires.isoformat(), "approved_by": ex.approved_by}
            if as_of < ex.expires:
                f.evidence = f.evidence | {"exception": ref, "status_before_exception": f.status}
                f.status = EXCEPTED
                f.reason = f"{f.reason} (excepted until {ex.expires:%Y-%m-%d}: {ex.reason})"
            else:
                f.evidence = f.evidence | {"expired_exception": ref}
            break
    return findings


def assess(
    system: LoadedSystem,
    controls: list[LoadedControl],
    store: EvidenceStore,
    as_of: datetime | None = None,
    exceptions: list[Any] | None = None,
) -> list[ControlResult]:
    as_of = as_of or datetime.now(UTC)
    results = []
    for lc in controls:
        c = lc.control
        if system.record.risk_tier not in c.applies_to_risk_tiers:
            findings = [Finding(c.id, NOT_APPLICABLE, system.record.id, "risk tier out of scope")]
        else:
            findings = RULES[c.check.rule](lc, system, store, as_of)
            findings = apply_exceptions(findings, exceptions or [], as_of)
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
