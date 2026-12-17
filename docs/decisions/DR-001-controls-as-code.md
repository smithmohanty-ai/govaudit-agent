# DR-001: Controls are code, checked against operating evidence

Status: accepted · Date: 2026-12-17

## Context

Governance for agent systems usually lives in documents: a policy says a person approves every refund, and an annual review asks whether that is true. Nobody can answer "did it hold for run 4,812 last Tuesday?" without reading logs by hand. Agents act thousands of times a day, so a sample-and-interview audit misses the one run that matters.

## Decision

1. **A control is a YAML file with an executable check.** It names its objective, the evidence it needs, the rule that decides PASS or FAIL, and draft mappings to frameworks. The mappings are labelled draft until a reviewer signs them off.
2. **Evidence is what the system emitted, not what someone wrote about it.** Traces (OpenTelemetry GenAI spans), approval events and eval results are ingested as they are. A control result cites the exact spans, approval and file digests it used.
3. **Approvals bind to an action digest.** The digest covers the tool name and its exact arguments. An approval for a different amount, a different run, after the action, or after expiry does not count, even though an approval exists.
4. **Missing evidence is its own status.** If the source says 1,000 runs and 997 arrived, the logging control is MISSING with the three run ids, not PASS on the 997.
5. **Findings are append-only and hash-chained.** Each finding includes the hash of the one before it, and the head hash is also kept outside the database, so an edit, a deleted entry or a cut tail is detected.

## Consequences

- A gap report can show the full chain for any FAIL: control, rule, run, spans, approval (or its absence).
- Controls need the evidence fields to exist in traces. Phase 1 uses a seeded generator so the demo runs offline; real exporters come later.
- Signing (Ed25519), freshness windows and exceptions are deliberately left for later phases.
