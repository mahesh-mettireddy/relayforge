# Restore and reconcile-only runbook (TASK-47, DEP-RB-03 restore steps 1 to 6)

Use after `scripts/ops/restore.py` has restored a backup into a new database. This runbook adds the exact commands. It does not replace DEP-RB-03 in `docs/DEPLOYMENT.md`.

## Rules

- Admission stays closed. `relay` and `api` stay stopped. Only one worker runs, serving the `rf-workflow` and `rf-read` task queues. The `rf-write` and `rf-model` queues have no worker, so no write or model call can run. The configuration switch is defined in the LLD and is not invented here. SPK-02 and T25 must confirm that no write adapter call is possible in this mode. Until they do, treat that as unverified.
- Never restore over the only copy. The tools restore only into a new, empty database and refuse a name equal to the source.
- Never mark an unknown outcome as success without evidence (INV-12). Never retry a non-idempotent unknown write automatically (INV-13). Manual attestation never completes a run (D-A23).

## Procedure

1. Run `restore.py` for `app`, then separately for `temporal` and `temporal_visibility` (needs `--expected-temporal-version`). Exit code 3 means row counts or RLS differ: stop and investigate. Exit 2 means refused and nothing was changed.

   ```
   python scripts/ops/restore.py --backup-dir <dir> --kind app --target-db <new db> --host <h> --port <p> --user <restore role> --pgpassfile <file> --key-file <key> --expected-manifest-sha256 <digest from the operations log> --i-understand-destructive
   ```
2. Roles must already exist: `restore.py` refuses before creating a database if `rf_admin` is missing or the restoring role cannot use it. Re-run the grant audit on the restored database and compare with `BACKUP_ROLE_AUDIT.md`. If the manifest schema is older than head, run the `migrate` job.
3. Start `temporal`, then the single reconcile-only worker. Point the reconcile role at the restored application database.
4. Print and run the checks as a role that bypasses RLS (`rf_backup` or the restore role). `python scripts/ops/restore.py --print-checks` prints every query with its explanation. They are read-only. The set is in `scripts/ops/reconcile_sql.py`:
   - `outbox_state_summary`, `outbox_would_redeliver_command`, `outbox_duplicate_command_rows`: outbox and command dedupe (command ID dedupe is the protection, T15). Expected: the second and third return no rows. Any row needs an explanation in the report.
   - `commands_delivered_not_applied`, `action_intents_claimed`, `action_attempts_unresolved`, `runs_needing_reconciliation`, `reconcile_queue_open`: the lists the reconciliation workflow resolves.
   - `rls_enabled_and_forced`: expected no rows.
   - `retention_jobs_since_backup`: input to the erasure step below.
5. Compare run state with Temporal workflow state: list runs without a workflow and workflows without a run, and give both lists to the reconciliation workflow (DEP-RB-03 step 4d).
6. Retention and erasure re-apply (RET-10, P0 is manual). Erased data can reappear after a restore because the backup predates the erasure. For every erasure or retention request recorded after `window_end_utc` in the manifest: take the list from the erasure log kept outside this database, re-run the documented erasure procedure for each, confirm with the verification query for that job, and record request ID, time and operator. Do not report the restore complete before this is done.
7. Verify policy versions, activation fingerprints and revocation epoch. Revoke activations that no longer match. Check the event projection against persisted events.
8. Write the reconciliation report (IDs only, no raw data or secrets). It must list every item that stays unresolved.
9. Authorization. A human writes the authorization file. The check is advisory record keeping: it changes nothing, nothing reads its exit code, and the reconcile-only worker mode it would protect does not exist in code yet. The reconciliation report must be a JSON object with `queries_run`, `unresolved_items`, `backup_id` and `target_db` (see the docstring of `reopen_gate.py`):

   ```json
   {"scope": "reopen-admission-and-enable-write-and-model-dispatch",
    "backup_id": "<sha256 of manifest.json>", "target_db": "<restored database>",
    "reconciliation_report": "<path to the report>", "reconciliation_report_sha256": "<sha256 of the report>",
    "unresolved_items_acknowledged": true, "authorized_by": "<name or id>", "authorized_at": "<ISO 8601 UTC>"}
   ```

   ```
   python scripts/ops/reopen_gate.py --authorization <file> --backup-dir <dir> --target-db <new db>
   ```
   Exit 0 only if the file is complete, the report exists and has not changed since, the manifest and database match, and the time is after the backup and not in the future.
10. Only after exit 0: start `relay`, then the worker with all five task queues, then gateway, api and the proxy. Keep admission closed until health and the smoke journey pass. Record restore time, data loss window, results and unresolved items.
