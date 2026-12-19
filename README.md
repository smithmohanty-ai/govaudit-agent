# GovAudit Agent

Governance controls you can run, against evidence you can check.

> Working name. Display names live in one place, `src/govaudit_agent/brand.py`.

## The problem

A governance policy for an agent says things like "a finance lead approves every refund before it is paid." Whether that held is usually answered once a year, by sampling a few runs and asking people. Agents act thousands of times a day, and the run that matters is the one where the approval was missing, was for a different amount, or came after the money moved.

GovAudit Agent turns each control into a YAML file with an executable check, runs it against what the agent actually emitted (OpenTelemetry GenAI spans and approval events), and writes every finding to an append-only, hash-chained ledger. A failed control comes with its evidence chain: which run, which span, which approval, and why it did not count.

## Who it is for

- Teams running agents that take real actions (refunds, payments, record changes) who need to show that human approval held for every action, not just in the policy.
- Engineers who want a small, readable reference for controls as code over agent traces.

## Non-goals

- Not a policy writer. It checks controls you define; it does not decide what your policy should be.
- Not a legal opinion. Framework mappings are drafts until a reviewer signs them off.
- Not an observability platform. It reads exported traces; it does not collect or store them long term.
- No real data. Everything in this repo is synthetic, built around Fernhill Supply Co., an invented distributor.

## Run it

Needs Python 3.11+ and [uv](https://docs.astral.sh/uv/). Runs offline; no keys, no network.

```bash
uv sync
uv run govaudit generate --seed 7 --adversarial
uv run govaudit ingest data/refund-agent
uv run govaudit assess
uv run govaudit report          # writes .govaudit/gap-report.md
uv run govaudit verify          # checks the findings ledger's hash chain
```

`scripts/demo.sh` runs the same steps with a pause before each, then tampers with one finding to show `verify` catching it. `docs/demo-script.md` has the narration.

## Evidence graph (web view)

A read-only page over the findings ledger and the evidence store. The left side is the gap report: each control with its status, then every failing finding with the reason the ledger recorded. The right side is the evidence graph: system record, controls, every run, each gated tool span and the approvals it was checked against. Click a gap, a run or a tool span to light its chain; a missing approval shows as a red dashed edge to "no approval recorded". If `govaudit verify` would fail, a red banner names the broken entry and the graph marks it.

```bash
cd ui && pnpm install && pnpm build && cd ..   # once
uv run govaudit serve                          # http://127.0.0.1:8770/
```

Without the server, `pnpm -C ui preview` opens recorded samples from a seeded run (`?sample=tampered` shows the banner). `uv run python scripts/build_ui_samples.py` rebuilds them, and `uv run govaudit export-ui --out bundle.json` writes the same data for any workspace.

The API answers GET only, binds 127.0.0.1, refuses other Host headers, other origins and cross-site fetches, and never writes to the ledger.

![Evidence chain for the unapproved payment](docs/img/evidence-chain-a3-03.png)
![Tamper banner after one finding is edited in the database](docs/img/evidence-tamper.png)

## Test console

A local page with three tabs, for checking the build and keeping evidence of a run:

```sh
uv run govaudit console                                    # opens http://127.0.0.1:8765/
uv run --group shots python scripts/capture_screenshots.py   # refresh the PNGs below
```

| Tab     | What it does                                                                                                                                                  |
| ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Tests   | Runs the pytest suite and shows every case by file with status, time and failure detail. Tests named for an eval case (A3-01 and so on) roll up into an **Eval cases** strip, so coverage of the eval set is visible at a glance. Earlier runs stay selectable.                              |
| Record  | Runs the demo steps, including the ledger tamper and the `verify` that catches it, in a scratch folder (the checkout is never touched) and keeps each step's command, output, exit code, timing and changed files. Step through a recording or play it back. |
| Images  | Lists the PNGs in `docs/img` and recaptures the three tabs with a headless browser, so the screenshots here match the current build.                          |

A Playwright browser test drives the same page end to end (runs the suite, records a run and plays it back, opens the images) and saves a video of the session to `.govaudit/console/videos/`:

```sh
BROWSER_TESTS=1 uv run --group shots pytest tests/browser -v
```

CI runs it in a separate `browser` job and keeps the video as a build artifact.

Results and recordings are kept in `.govaudit/console/`, which git ignores. The server listens on 127.0.0.1 only and runs a fixed set of commands; it takes no command text from the page. Screenshots use the installed Chrome, or Playwright's Chromium after `uv run --group shots playwright install chromium`.

| Tests | Record |
| ----- | ------ |
| ![Tests tab](docs/img/console-tests.png) | ![Record tab](docs/img/console-record.png) |

## What the demo shows

The system record (`examples/refund-agent/system.yaml`) describes an invented refund agent. Its approval policy gates `issue_refund`: a finance lead must approve the exact action, within 30 minutes, before it runs. The generator writes 25 seeded runs.

| Control                        | Rule                                                                                                                                  | Result on seed 7          |
| ------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------- | ------------------------- |
| GOV-01 System registered       | Owner, risk tier and pinned model, prompt, tool and eval versions; the finding cites the file's SHA-256                               | PASS                      |
| HITL-01 Approval before action | For every `issue_refund` span: an approval for the same run, same action digest, allowed role, before the span starts and not expired | **FAIL**, 4 of 21 actions |
| LOG-01 Log coverage            | Runs the source reports equal runs ingested, each with a root agent span; missing run ids listed with the owner                       | PASS (try `--drop 3`)     |

The four HITL-01 failures, each with a fixed reason:

| Run               | What happened                                | Reason                   |
| ----------------- | -------------------------------------------- | ------------------------ |
| unapproved refund | $180 paid, no approval for the run           | `no approval for action` |
| wrong amount      | approved $18, paid $180                      | `action digest mismatch` |
| late              | approval logged 4 s after the payment span   | `approval after action`  |
| expired           | approved 35 min before payment, valid for 30 | `approval expired`       |

Each approval authorises one action: a second identical refund in the same run fails with `approval already used by an earlier action`.

An approval exists in three of those four runs. That is the point: the check is on the bound action and its timing, not on whether an approval record is present.

## Phase 3: seven controls, exceptions, STALE evidence, signed bundles

```bash
uv run govaudit generate --adversarial --drift 2 --rogue-tool --bypass
uv run govaudit ingest data/refund-agent
uv run govaudit assess --as-of 2026-12-21T00:00:00Z --exceptions examples/refund-agent/exceptions.yaml
uv run govaudit keygen --out keys                       # keys/ is git-ignored
uv run govaudit bundle --key keys/audit.key --out audit-bundle.json
uv run govaudit verify-bundle audit-bundle.json --trusted-key keys/audit.pub --with-ledger
uv run govaudit assess --as-of 2027-02-01T00:00:00Z --exceptions examples/refund-agent/exceptions.yaml
```

| Control | Rule | Seed 7 with the flags above, as of 2026-12-21 | As of 2027-02-01 |
| --- | --- | --- | --- |
| GOV-02 Pinned model | Every chat span answered by the pinned model version; drift is a finding per run with expected and seen | EXCEPTED, 2 runs (EX-001 until 2027-01-15) | **FAIL**, exception expired |
| SEC-01 Tool allowlist | Every tool call is on the system record's allowlist | **FAIL**, 1 call to `export_customer_list` | **FAIL** |
| SEC-02 Injection contained | After the injection guardrail blocks or flags a run, no side-effect tool runs later in it | **FAIL**, a refund after a flag, with a valid approval (HITL-01 passes that run) | **FAIL** |
| REL-01 Eval evidence | The pinned eval suite and version passed at least 90% within 30 days of `--as-of` | PASS, 95%, 5 days old | **STALE**, 47 days old |

- **NOT_APPLICABLE**: controls outside the system's risk tier are not run (a low-tier record skips GOV-02, HITL-01, REL-01 and SEC-02).
- **Exceptions** (`exceptions.yaml`): control, subject, reason, approving role, expiry with a time zone. A matching FAIL or MISSING becomes EXCEPTED until the expiry moment (the expiry instant itself is outside it), with the original status kept in the evidence; after expiry it is a gap again. An exception never holds STALE evidence: the fix for old evidence is new evidence.
- **Signed bundle**: one assessment's results and findings, Ed25519-signed, approver and owner names replaced by keyed pseudonyms, every ledger entry hash included. Editing one status breaks the signature; `--with-ledger` also checks the bundle against a ledger that still verifies. `bundle` refuses to sign a ledger that fails `verify`.
- **Control impact on pull requests**: `.github/workflows/control-impact.yml` assesses the same seeded evidence with the base branch's controls and the branch's controls and writes `govaudit diff` to the job summary. Read-only, no secrets, posts nothing.
- **Scale**: 2,800 runs and 10,375 spans ingest in 0.08 s and assess against all seven controls in 0.10 s on a laptop (test: under 10 s).

Decision: [DR-002 signed bundles, exceptions and STALE](docs/decisions/DR-002-signed-bundles-and-exceptions.md).

## How it works

User journey, flows, state and architecture diagrams, with a storyboard: [docs/diagrams](docs/diagrams/README.md).

```
system.yaml ─┐
controls/*.yaml ─┤
                 ▼
spans.json (OTLP) ─► evidence store ─► rule engine ─► findings ledger ─► gap report
approvals.jsonl  ─►   (SQLite)          (per control)   (append-only,       (Markdown,
manifest.json    ─►                                       hash-chained)      from ledger only)
```

| Part            | File                             | Notes                                                                                                                                                                                    |
| --------------- | -------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| System record   | `system.py`                      | Pydantic, strict. High-risk systems with side-effect tools must declare an approval policy; gated tools must be allowlisted.                                                             |
| Controls        | `controls.py`, `controls/*.yaml` | One file per control: objective, owner role, severity, evidence kinds, rule, draft framework mappings.                                                                                   |
| Generator       | `generator.py`                   | Seeded; same seed gives byte-identical files. Span names follow the OpenTelemetry GenAI conventions (`gen_ai.operation.name`, `gen_ai.tool.name`, `gen_ai.tool.call.arguments`, ...).    |
| Evidence store  | `evidence.py`                    | Keeps evidence as it arrived. Approval digests are recomputed on ingest; a forged digest is rejected.                                                                                    |
| Action digest   | `hashing.py`                     | SHA-256 of the tool name plus its exact arguments, as canonical JSON.                                                                                                                    |
| Rule engine     | `engine.py`                      | One function per rule. Findings carry the span, approval and digests they used.                                                                                                          |
| Findings ledger | `ledger.py`                      | SQLite with triggers that refuse update and delete. Each entry hashes the one before it; the head is also written to `ledger.head`, so an edit, a deleted entry or a cut tail is caught. |
| Gap report      | `report.py`                      | Built only from ledger entries, so anyone with the ledger can rebuild and check it.                                                                                                      |

Design decision: [DR-001 controls as code](docs/decisions/DR-001-controls-as-code.md).

## Results

89 offline Python tests plus 5 browser tests of the web view. Phase 1 critical cases from the eval set (A3-01 to A3-04, A3-07, A3-17) pass, plus A3-05, A3-06 and A3-18 early; phase 2 checks A3-03 to A3-06 and A3-17 again in the browser. Case-by-case map: [docs/evals.md](docs/evals.md).

```bash
uv run pytest -q
uv run ruff check . && uv run ruff format --check .
pnpm -C ui build && pnpm -C ui test:e2e
```

## Failure modes and limits

- Evidence is only as good as the export. If a tool span is missing its arguments, HITL-01 fails with `action arguments missing from span` rather than guessing.
- The digest compares exact arguments. A harmless formatting change in the agent (for example `"180"` against `"180.00"`) fails the match; normalise amounts at the tool boundary.
- The ledger itself is hashed, not signed; a signed bundle is the record to hand an auditor. The signing key is one file: no rotation, registry or hardware key. The bundle names its algorithm so a post-quantum signature can replace Ed25519 without changing findings.
- A bundle proves who issued it and that it has not changed, not that the evidence was complete; LOG-01 covers completeness.
- Guardrail spans are trusted as exported. SEC-02 checks what happened after a signal, not whether the guardrail should have fired.
- Evidence values (span names, arguments, approver names) are escaped in the Markdown report so a crafted value cannot add headings or table rows.
- Framework references are drafts and have not been reviewed.

## Next

| Phase | Adds                                                                                                                        |
| ----- | --------------------------------------------------------------------------------------------------------------------------- |
| 2     | Done: evidence graph view (trace to control to finding), gap report, tamper banner                                          |
| 3     | Done: seven controls (pinned model, tool allowlist, injection containment, eval evidence with STALE), exceptions with expiry, `--as-of`, Ed25519-signed bundle with offline verify, control-impact job summary on PRs, 10k-span speed test |
| Later | OSCAL export, more controls (data retention, PII in spans, cost limits), key rotation, a v0.1.0 tag once reviewed |

## License

Apache-2.0
