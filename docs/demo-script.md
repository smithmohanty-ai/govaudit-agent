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
