# Tasks: L2 Governed write

Generated from `docs/TASKS.md` by `scripts/ci/sync_kiro_specs.py`. Do not edit by hand.
A box is checked only for a VERIFIED task (the status text starts with VERIFIED).
Heavy verification runs in GitHub Actions (ADR-23). Do not run the Docker stack locally.

- [ ] TASK-32 Approval store and canonical action hash
  - Depends: TASK-31, TASK-18. Exit: `ci-security` (T09, T10). Status: NOT_STARTED
- [ ] TASK-53 Run workflow L2 extensions: AWAITING_APPROVAL, dispatch states, NEEDS_RECONCILIATION paths
  - Depends: TASK-33, TASK-34. Exit: `ci-reliability` (T05, T12, T14). Status: NOT_STARTED
- [ ] TASK-34 Executor: intent, DSP-03 claim, fencing, receipts, audit
  - Depends: TASK-32, TASK-33. Exit: `ci-reliability` (T12, T13). Status: NOT_STARTED
- [ ] TASK-35 Verifier and reconciliation (lookup, quarantine, attestation rules)
  - Depends: TASK-34. Exit: `ci-reliability` (T12). Status: NOT_STARTED
- [ ] TASK-36 Write adapter for the ticket service (idempotent)
  - Depends: TASK-22, TASK-34. Exit: `ci-integration`. Status: NOT_STARTED
- [ ] TASK-37 Activation, invalidation, revocation
  - Depends: TASK-28, TASK-32. Exit: `ci-integration` (T17). Status: NOT_STARTED
- [ ] TASK-38 Approval Inbox and Mission Control UI
  - Depends: TASK-29, TASK-32. Exit: `ci-browser` (T27). Status: NOT_STARTED
- [ ] TASK-39 Chaos suite: worker kill, relay crash, concurrent approval, stale approval
  - Depends: TASK-34. Exit: `ci-reliability`. Status: IN_PROGRESS. chaos suite (worker and relay SIGKILL, interrupted dispatch) green in `ci-reliability` run 474075
- [ ] TASK-40 Audit before and after dispatch, audit failure blocks write
  - Depends: TASK-34. Exit: `ci-security` (T22). Status: NOT_STARTED
- [ ] TASK-41 Write-capability registration gate in CI (ADR-22 list)
  - Depends: TASK-39, TASK-40. Exit: `ci-release`. Status: NOT_STARTED
- [ ] TASK-42 Independent review of security-sensitive modules
  - Depends: TASK-31, TASK-32, TASK-33, TASK-34, TASK-35, TASK-36, TASK-37, TASK-38, TASK-39, TASK-40. Exit: REVIEWS.md. Status: BLOCKED (no independent reviewer available)
