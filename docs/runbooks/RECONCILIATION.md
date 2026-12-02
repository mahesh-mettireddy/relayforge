# Reconciliation after restore or incident (DEP-RB-03 step 4, T15, INV-12, INV-13)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- Admission closed. `relay` and `api` stopped. Only a worker serving `rf-workflow` and `rf-read` is running (the switch is defined in the LLD and is not invented here).
- A role that bypasses RLS for the read-only checks.

## Commands

```
python scripts/ops/restore.py --print-checks
python scripts/ops/reopen_gate.py --help
```
The full procedure with every query explained is [RESTORE_RECONCILE_ONLY.md](RESTORE_RECONCILE_ONLY.md). The queries are defined in `scripts/ops/reconcile_sql.py`.

## Expected

- `outbox_would_redeliver_command` and `outbox_duplicate_command_rows` return no rows. `rls_enabled_and_forced` returns no rows. Every other row is listed in the report with an explanation.

## Verification

- A reconciliation report with IDs only exists, lists every unresolved item, and its SHA-256 is in the authorization file. `reopen_gate.py` exits 0 only if the file is complete and the report is unchanged.

## Recovery

- Leave unresolved items quarantined. Manual attestation never completes a run (D-A23). Do not mark an unknown outcome as success without evidence.

## Known limitations

- The `ReconciliationWorkflow` and its Schedule are not implemented. Items such as the read-only worker mode are unverified until SPK-02 and T25.
- Comparing run state with Temporal workflow state has no tool yet.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.
