# Phase 1 demo: recording script (about 60 seconds)

Setup: terminal at 120 columns, font 16 pt or larger, dark theme, repo root. Run `uv sync` once before recording so nothing downloads on camera. Start the recording, then run `scripts/demo.sh`; it pauses before each step, so press Enter when you finish each line of narration.

| Time | On screen                                 | Say                                                                                                                                                                                                                               |
| ---- | ----------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 0:00 | README title                              | "A policy says a finance lead approves every refund before it is paid. This checks whether that actually held, run by run. This is GovAudit Agent."                                                                               |
| 0:06 | `validate`                                | "The refund agent is registered: owner, risk tier, and the exact model, prompt and tool versions. Three controls are YAML files with a rule each."                                                                                |
| 0:14 | `generate` and `ingest`                   | "Twenty-five synthetic runs from an invented company, as OpenTelemetry GenAI spans, plus the approval events. Seeded, so the demo is identical every time."                                                                       |
| 0:22 | `assess`, red FAIL lines                  | "Registration passes, coverage passes, human approval fails four times: one payment with no approval, one approved for 18 dollars but paid 180, one approved after the money moved, one approved 35 minutes earlier and expired." |
| 0:36 | Evidence chain for the unapproved payment | "For the unapproved payment, the report shows the chain: the policy, the run, the exact tool span and arguments, and no approval anywhere for that run."                                                                          |
| 0:46 | `verify` PASS                             | "Every finding sits in an append-only, hash-chained ledger."                                                                                                                                                                      |
| 0:50 | Edit, then `verify` FAIL                  | "If someone flips that FAIL to PASS in the database, verify points to the exact entry that was changed."                                                                                                                          |
| 0:57 | Back to README                            | "Controls as code, checked against what the agent actually did. Next: a visual evidence graph."                                                                                                                                   |

## After recording

- Trim to about 60 seconds; keep the four red FAIL lines and the integrity FAIL on screen for at least 2 seconds each.
- Upload the video as an asset on a GitHub release (for example `v0.0.1-demo`), or drag it into the README editor on GitHub. Video files are in `.gitignore` and stay out of git history.

# Phase 2 demo: evidence graph (about 60 seconds)

Setup: browser at 125% zoom, window 1440 wide. Run `scripts/demo.sh` up to `assess` (or the four commands in the README) so `.govaudit/` holds a fresh assessment, build the page once (`pnpm -C ui install && pnpm -C ui build`), then `uv run govaudit serve` and open http://127.0.0.1:8770/.

| Time | On screen | Say |
| ---- | --------- | --- |
| 0:00 | Whole page, green "Ledger verified" bar | "Same assessment as the terminal demo, now as a graph. Left is the gap report, right is every run the refund agent made." |
| 0:08 | Controls list | "Registration and log coverage pass. Human approval fails four times." |
| 0:14 | Click "HITL-01 FAIL: no approval for action" | "One click lights the chain: system record, the run, the refund span for 180 dollars, and a red dashed edge to no approval recorded." |
| 0:26 | Evidence chain panel | "Every line comes from the ledger entry, with its number and hash. The reasons are the CLI report's words." |
| 0:34 | Click the digest-mismatch gap | "Here an approval exists, but it was for 18 dollars. The digests do not match." |
| 0:42 | Terminal: run the tamper step from `scripts/demo.sh`, then Reload | "Now flip that first FAIL to PASS directly in the database and reload." |
| 0:50 | Red banner, "Show entry 7" | "The page refuses to trust it: integrity fails at entry 7, and the graph still shows that payment had no approval." |
| 0:57 | Back to the graph | "Read-only, local, and checkable by anyone holding the ledger." |

## Phase 3 demo: beyond approvals (about 2 minutes)

1. `uv run govaudit generate --adversarial --drift 2 --rogue-tool --bypass` and `ingest`. "Same agent, three new problems: the provider changed the model version, one run called a tool nobody allowed, and one run paid a refund after the injection guard flagged it."
2. `assess --as-of 2026-12-21T00:00:00Z --exceptions examples/refund-agent/exceptions.yaml`. Point at SEC-02: "HITL-01 passes that run because the approval was real. SEC-02 fails it because nothing should pay out after an injection flag." Point at GOV-02 EXCEPTED: "Governance accepted the drift until January 15, in writing, in the repo."
3. Same command with `--as-of 2027-02-01T00:00:00Z`. "The exception expired, so drift is a FAIL again, and the eval evidence is 47 days old, so REL-01 is STALE, not PASS."
4. `keygen`, `bundle`, `verify-bundle --with-ledger`. "This file goes to the auditor. No approver names, just roles and digests. Signed." Edit one status in the JSON, run `verify-bundle` again: signature fails.
5. Close on the PR job summary: "Change a control and the pull request shows which controls got better or worse on the same evidence."
