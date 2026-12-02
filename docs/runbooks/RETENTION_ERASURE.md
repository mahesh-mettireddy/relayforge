# Retention and erasure (RET-08, RET-10, TASK-46)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- DSNs in the environment of the job only: `RELAYFORGE_RETENTION_ADMIN_DSN` (`rf_admin`, mounted only into this job) and `RELAYFORGE_RETENTION_WORKER_DSN` (`rf_worker`). Never as arguments.
- For an erasure, a READY export for deletion exists for the tenant (export-for-deletion).
- Legal holds reviewed. Held artifacts are skipped and reported.

## Commands

```
python -m relayforge.entrypoints.retention
python -m relayforge.entrypoints.retention erase <tenant id> <export id>
```
The first form schedules purge jobs per active tenant from `workspace_settings.retention_days`, runs due jobs, then runs pending audit exports. The second schedules and runs one tenant erasure.

## Expected

- Exit 0: nothing failed. Exit 1: at least one job or export ended FAILED. Exit 2: a DSN variable is missing. An erasure exits 0 only when the job state is VERIFIED.

## Verification

- The log line `erasure job=... state=VERIFIED` and the verification query for the job. Record request ID, time and operator in the erasure log kept outside this database.
- The code is covered by `tests/unit/retention` and `tests/integration/retention`. The integration tests need PostgreSQL.

## Recovery

- Re-running is the recovery for an interrupted job (jobs are resumable). After a database restore, re-apply every erasure recorded after the backup window ([RESTORE_RECONCILE_ONLY.md](RESTORE_RECONCILE_ONLY.md) step 6).

## Known limitations

- Scope of `state=VERIFIED`: the erasure job removes artifact blobs only (review round A, B-11). Run goals, proposal arguments, entity values, commands, outbox, idempotency keys, sessions, principals and Temporal history remain after the job reports VERIFIED. Do not tell a customer a tenant is erased on the strength of that log line. Nothing in the repository moves a tenant to DELETING yet (tests set it by SQL).
- Categories with unset retention days are skipped without a log line (B-12). Check `workspace_settings.retention_days` by hand for every class.

- The scheduler that invokes the job periodically is not in the repository.
- Erased data remains in backups until they expire (RET-08). Automatic replay of the erasure log is P1, manual for P0.
- Not exercised in this session.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.
