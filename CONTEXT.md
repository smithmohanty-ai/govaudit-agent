# GovAudit

An assessment judges what an AI system actually did, from its exported evidence, against controls written as code, and records every finding in a ledger an auditor can verify.

## The system under audit

**System record**:
The declaration of one AI system: owner, risk tier, pinned model, allowed tools and eval suite.
_Avoid_: system card, manifest, config

**Risk tier**:
The low, medium or high rating on the system record that decides which controls apply.
_Avoid_: criticality, risk level

**Run**:
One end-to-end execution of the audited agent, made of spans.
_Avoid_: trace, session, conversation

**Span**:
One recorded operation inside a run: a model call, a tool call, an approval or a guardrail signal.
_Avoid_: event, log line, step

**Approval**:
A person's recorded consent to one bound action, with its digest.
_Avoid_: sign-off, human review

**Eval report**:
The result of the system's pinned eval suite at a point in time.
_Avoid_: test run, benchmark

## Judging

**Control**:
A named requirement with a rule, a severity and the risk tiers it applies to.
_Avoid_: policy, check, requirement

**Rule**:
The logic that turns evidence into findings for a control.
_Avoid_: check, test, policy

**Assessment**:
One evaluation of a system against its controls as of a given moment.
_Avoid_: audit, scan, evaluation

**As-of**:
The moment an assessment is judged at; it decides staleness and exception expiry.
_Avoid_: run date, now, timestamp

**Finding**:
One rule's verdict on one subject (a run or the system), with the evidence it used.
_Avoid_: result, issue, violation

**Gap**:
A finding that is FAIL, MISSING or STALE.
_Avoid_: failure, violation, non-compliance

**STALE**:
Evidence that existed but is older than its control allows at the as-of moment.
_Avoid_: expired, outdated

**Exception**:
An approved, time-limited acceptance of a FAIL or MISSING finding for one control and subject. It never covers STALE, and it ends at the instant it expires.
_Avoid_: waiver, override, suppression

**EXCEPTED**:
A gap held by an exception that has not expired; the original status stays in the evidence.
_Avoid_: waived, suppressed, passed

## Proving

**Findings ledger**:
The append-only, hash-chained record of every assessment and finding.
_Avoid_: log, audit trail, history

**Audit bundle**:
One assessment's results and findings, with personal names pseudonymised, signed by the issuer for offline verification.
_Avoid_: report, export, package

**Control impact**:
The control-by-control change between two assessments of the same evidence.
_Avoid_: diff, delta, regression report
