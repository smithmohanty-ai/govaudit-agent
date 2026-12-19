# DR-002: Signed audit bundles, exceptions with expiry, and STALE evidence

- Status: accepted
- Date: 2026-12-18

## Context

Phase 1 hashes the findings ledger but does not sign it: anyone who can rewrite both the database and the head file can rebuild a consistent chain. An auditor outside the team also needs the result without the evidence store, which holds approver names. Two more gaps: a team sometimes accepts a known gap for a while (a provider changed the model version and a re-eval is booked), and a control that passed on old evidence is not the same as one that passed on fresh evidence.

## Decision

1. **Signed bundle.** `govaudit bundle` writes one assessment's results and findings, signed with Ed25519. Personal names under `approver` and `owner` are replaced by an HMAC pseudonym keyed by a secret derived from the signing key, so a list of likely names cannot reverse them; roles stay, because controls check roles. The bundle carries every ledger entry hash for the assessment and the head hash. `verify-bundle --trusted-key` checks the signature offline; `--with-ledger` also ties the bundle back to a ledger that still verifies.
2. **Refuse to sign a broken ledger.** `bundle` runs `verify` first and stops on any break.
3. **Exceptions with expiry.** An exception names a control, a subject (a run, the system, or `*`), a reason, the approving role and an expiry with a time zone. Until it expires it turns a matching FAIL or MISSING into EXCEPTED; `expires` is the first moment it no longer applies. It does not hold STALE: an accepted gap is a decision about the system, while old evidence is fixed by producing new evidence, and letting an exception cover it would let an eval lapse indefinitely behind paperwork. the finding keeps its original status and the exception in its evidence. After expiry the gap is back, with the expired exception noted. One exception never clears a whole control unless it matches every gap.
4. **STALE.** Evidence with an age limit (REL-01: the pinned eval suite, 30 days) is judged against `--as-of`. Old evidence is STALE, which counts as a gap.
5. **Control impact on pull requests.** A read-only workflow assesses the same seeded evidence with the base branch's controls and the branch's controls and writes the diff to the job summary. It posts nothing and needs no secrets.

## Consequences

- A bundle proves who issued it and that it has not changed; it does not prove the evidence was complete. LOG-01 covers that.
- The signing key is a single file. Rotation, a key registry and hardware-backed keys are out of scope. The bundle records the algorithm, so a move to a post-quantum signature (for example ML-DSA) changes `bundle.py` and the verifier, not the format of findings.
- Status names, the gap set, what an exception may hold and the severity order live in one module (`status.py`); the CLI, report, bundle diff and web view ask it rather than keeping copies.
- Exceptions are data in the repo, so they are reviewed like code and show in the control-impact diff.
