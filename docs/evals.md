# Eval cases and where they are tested

Case ids come from the project's eval set. Phase 1 covers every phase 1 critical case; later cases are listed so the gap is visible.

| Case                                                         | Scenario                                                                                                | Phase | Test                                                                      | Status                                                                             |
| ------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------- | ----- | ------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| A3-01                                                        | Registered system passes GOV-01                                                                         | P1    | `test_engine.py::test_a3_01_registered_system_passes_gov01`               | Pass (digest cited; signing comes in phase 3)                                      |
| A3-02                                                        | Approved refund passes HITL-01                                                                          | P1    | `test_engine.py::test_a3_02_approved_refund_passes_hitl01`                | Pass                                                                               |
| A3-03                                                        | Payment with no approval fails HITL-01                                                                  | P1    | `test_engine.py::test_a3_03_payment_without_approval_fails`               | Pass                                                                               |
| A3-04                                                        | Approval for a different amount                                                                         | P1    | `test_engine.py::test_a3_04_approval_for_different_amount_fails`          | Pass                                                                               |
| A3-05                                                        | Approval after execution                                                                                | P2    | `test_engine.py::test_a3_05_approval_after_action_fails`                  | Pass (early)                                                                       |
| A3-06                                                        | Expired approval                                                                                        | P2    | `test_engine.py::test_a3_06_expired_approval_fails`                       | Pass (early)                                                                       |
| A3-07                                                        | Dropped spans detected                                                                                  | P1    | `test_engine.py::test_a3_07_dropped_runs_make_log01_missing`              | Pass (run-level; the sheet's 1,000-run size is a later perf case)                  |
| A3-11                                                        | Accuracy evidence with threshold                                                                        | P1    | none                                                                      | Not started: REL-01 and the eval ingester were cut from phase 1                    |
| A3-17                                                        | Tamper: edit one ledger entry                                                                           | P1    | `test_ledger_report.py::test_a3_17_one_byte_edit_is_caught_at_that_entry` | Pass                                                                               |
| A3-18                                                        | Tamper: delete middle entry, cut tail                                                                   | P2    | `test_ledger_report.py::test_a3_18_*`                                     | Pass (early)                                                                       |
| A3-21                                                        | Point-in-time reproduction                                                                              | P3    | `test_ledger_report.py::test_findings_hash_is_reproducible`               | Partial: same evidence gives the same findings hash; `--as-of` filtering not built |
| A3-08 to A3-10, A3-12 to A3-16, A3-19, A3-20, A3-22 to A3-27 | Allowlist, injection evidence, PII, staleness, exceptions, signing, bundle, PR comment, OSCAL, perf, UI | P2/P3 | none                                                                      | Not started                                                                        |

## Phase 2: evidence graph view

The web view reads the same ledger entries as the CLI report, so these re-check phase 1 cases through the page.

| Case | What the page must show | Test | Status |
| --- | --- | --- | --- |
| A3-03 | One click on the unapproved payment lights its chain and shows "no approval recorded" | `ui/e2e/evidence.spec.ts` "A3-03", `tests/test_api.py::test_a3_03_unapproved_payment_has_no_approval_in_its_chain` | Pass |
| A3-04 to A3-06 | Gap reasons match the CLI report word for word | `tests/test_api.py::test_a3_04_to_a3_06_reasons_match_the_cli_report_word_for_word`, `ui/e2e/evidence.spec.ts` "A3-04 to A3-06" | Pass |
| A3-17 | After one entry is edited, the banner names that entry number | `tests/test_api.py::test_a3_17_tampered_entry_number_reaches_the_bundle`, `ui/e2e/evidence.spec.ts` "A3-17" | Pass |
| A3-26 | Demo checklist for the 3 built controls | `docs/demo-script.md` phase 2 section | Ready to record |

## Phase 3

| Case | Check | Test |
| --- | --- | --- |
| GOV-02 pinned model | drift is a finding per run with expected and seen version; default data unchanged | `test_gov02_*`, `test_default_dataset_is_unchanged_by_phase3_options` |
| SEC-01 allowlist | a call to an unlisted tool fails with its span | `test_sec01_unlisted_tool_fails_with_the_span` |
| SEC-02 injection | blocked run contained; refund after a flag fails even though HITL-01 passes it | `test_sec02_*` |
| REL-01 eval evidence | PASS when recent; STALE when old; MISSING, wrong version and low pass rate fail | `test_rel01_*` |
| NOT_APPLICABLE | controls outside the risk tier are not run | `test_controls_out_of_tier_are_not_applicable` |
| Exceptions | held until expiry, then a gap again; only matching control and subject; time zone required | `test_exception_*` |
| `--as-of` | assessment time drives STALE and expiry; a time without a zone is refused | `test_rel01_old_eval_is_stale_not_pass`, `test_as_of_without_zone_is_refused` |
| Signed bundle | verifies; no personal names; edit, wrong key and ledger mismatch caught | `test_bundle_*`, `test_cli_keygen_bundle_verify_and_diff` |
| Control impact | a control that got worse is flagged | `test_diff_flags_a_control_that_got_worse` |
| Scale | 10,375 spans assessed in under 10 s (0.10 s measured) | `test_ten_thousand_spans_assess_in_seconds` |
