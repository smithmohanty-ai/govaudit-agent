"""Runs an assessment and records it in the findings ledger."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from .controls import LoadedControl
from .engine import ControlResult, assess, findings_hash
from .evidence import EvidenceStore
from .exceptions import ControlException
from .ledger import FindingsLedger
from .system import LoadedSystem


@dataclass(frozen=True)
class AssessmentRun:
    assessment_id: str
    results: list[ControlResult]
    findings_hash: str
    head_seq: int
    head_hash: str


def run_assessment(
    system: LoadedSystem,
    controls: list[LoadedControl],
    store: EvidenceStore,
    ledger: FindingsLedger,
    as_of: str | None = None,
    exceptions: list[ControlException] | None = None,
) -> AssessmentRun:
    as_of = as_of or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    when = datetime.fromisoformat(as_of.replace("Z", "+00:00"))
    if when.tzinfo is None:
        raise ValueError("--as-of needs a time zone, for example 2026-12-21T00:00:00Z")
    results = assess(system, controls, store, as_of=when, exceptions=exceptions)
    fh = findings_hash(results)
    aid = ledger.next_assessment_id()
    ledger.append(
        aid,
        "assessment_started",
        {
            "as_of": as_of,
            "system": {
                "id": system.record.id,
                "name": system.record.name,
                "path": system.path,
                "digest": system.digest,
            },
            "controls": [
                {"id": c.control.id, "version": c.control.version, "digest": c.digest}
                for c in controls
            ],
            "frameworks": {
                c.control.id: [m.model_dump() for m in c.control.frameworks] for c in controls
            },
            "evidence_counts": {
                "spans": store.span_count(),
                "runs": len(store.run_ids()),
                "approvals": store.approval_count(),
                "eval_reports": len(store.eval_reports()),
            },
            "exceptions": [e.model_dump(mode="json") for e in exceptions or []],
        },
    )
    for r in results:
        for f in r.findings:
            ledger.append(aid, "finding", asdict(f) | {"control_version": r.control_version})
    seq, h = ledger.append(
        aid,
        "assessment_completed",
        {
            "findings_hash": fh,
            "results": [
                {
                    "control_id": r.control_id,
                    "title": r.title,
                    "severity": r.severity,
                    "rule": r.rule,
                    "status": r.status,
                    "checked": r.checked,
                    "counts": dict(Counter(f.status for f in r.findings)),
                }
                for r in results
            ],
        },
    )
    return AssessmentRun(aid, results, fh, seq, h)
