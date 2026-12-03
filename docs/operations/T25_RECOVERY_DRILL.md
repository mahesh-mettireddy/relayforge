# T25 recovery drill plan (TASK-47, DEP-RB-03, NFR-16)

**STATUS: NOT EXECUTED.** This is a plan. No drill has been run against a full stack, no RTO or RPO has been measured, and none is claimed anywhere in this repository. The only parts exercised so far are the backup and restore scripts against a disposable PostgreSQL cluster (see `docs/evidence/operational-readiness/`), which is not the T25 drill.

Per DEP-RB-03 the drill result is the only basis for any RTO or RPO statement. Targets are an owner decision. Fill the result table only from recorded measurements.

## Preconditions

- A disposable stack (not production, not the demo that judges use). Compose, Temporal and the application run on it, which needs Docker or the CI runner (`ci-reliability`). It cannot run in the Kiro Cloud sandbox.
- `rf_backup` grants fixed per `BACKUP_ROLE_AUDIT.md`.
- Backup key and a read-only Temporal backup role exist (`BACKUP_KEY_MANAGEMENT.md`).
- Seed data: at least two tenants, runs in several states, an action intent in a claimed state with the write adapter call counter at zero, delivered and undelivered outbox rows, one erasure recorded after the backup time.

## Steps and measurement hooks

Each hook is a timestamp written to the drill log in UTC (`date -u +%FT%TZ`) at that moment. Do not estimate.

| Step | Action | Hook |
|------|--------|------|
| 1 | Seed data and note the last committed write | `T_last_write` |
| 2 | Quiesce: stop admission, stop relay, drain worker | `T_quiesce_start`, `T_quiesce_end` |
| 3 | `backup.py` for app, temporal, temporal_visibility | `T_backup_start`, `T_backup_end` (the manifest also holds the window) |
| 4 | Off-host copy and checksum verify | `T_copy_end` |
| 5 | Write more data after the backup (including the post-backup erasure request) | `T_post_backup_write` |
| 6 | Simulate loss: stop the stack, discard the databases | `T_failure` |
| 7 | `restore.py` app, then temporal and temporal_visibility, each into a new database | `T_restore_start`, `T_restore_app_end`, `T_restore_temporal_end` |
| 8 | Reconcile-only mode, run `docs/runbooks/RESTORE_RECONCILE_ONLY.md` checks | `T_reconcile_start`, `T_reconcile_end` |
| 9 | Authorization file, `reopen_gate.py` exit 0, start full worker, relay, api | `T_authorized`, `T_reopen` |
| 10 | Journey smoke test (T26) | `T_smoke_pass` |

## Derived values (computed from the hooks, not assumed)

- Recovery time observed: `T_reopen - T_failure`. This is one observation, not an RTO. An RTO statement needs the owner's target and repeated runs.
- Data loss window observed: `T_failure - T_backup_end` for committed writes, checked against the actual rows missing after restore. Compare with `T_post_backup_write`.
- Restore duration per database: step 7 hooks.
- Reconciliation duration: `T_reconcile_end - T_reconcile_start`.

## Assertions (pass or fail, each recorded with its evidence)

1. Per-tenant row counts after restore equal the manifest (restore.py exit code 0, no `count_mismatches`).
2. RLS is enabled and forced on all tenant tables after restore (`rls_enabled_and_forced` returns no rows).
3. Write adapter call counter stays zero from `T_restore_start` until step 9 (the DEP-RB-03 verification sentence).
4. No outbox row already DELIVERED is delivered again, and `outbox_would_redeliver_command` returns no rows or each row is explained.
5. The claimed intent is listed by `action_intents_claimed` and resolved only with evidence from the independent read capability (INV-12, INV-13). It is not retried automatically.
6. Admission, write and model queues stay closed until the operator has a complete authorization record (`reopen_gate.py` exits 0). `reopen_gate.py` is advisory: it checks a record and enforces nothing, and the reconcile-only worker mode does not exist in code. This assertion cannot pass until a task adds that mode, and DEP-21 stays unmet until T25 runs.
7. The post-backup erasure request is re-applied by hand and recorded (RET-10 limitation).
8. A restore from a copy fetched from the off-host destination succeeds.
9. Negative: restore into an existing non-empty database is refused, a corrupted file is refused, an expired manifest is refused.

## Result record (empty until a drill runs)

| Field | Value |
|-------|-------|
| Drill date | NOT EXECUTED |
| Stack and image versions | NOT EXECUTED |
| Hooks recorded | NOT EXECUTED |
| Observed recovery time | NOT EXECUTED |
| Observed data loss window | NOT EXECUTED |
| Assertions 1 to 9 | NOT EXECUTED |
| Unresolved items | NOT EXECUTED |
| RTO / RPO statement | None. Owner target needed, then repeated drills |
