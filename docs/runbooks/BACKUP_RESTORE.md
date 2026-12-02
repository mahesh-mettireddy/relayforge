# Backup and restore (DEP-RB-03, DEP-21, T25)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- The backup role `rf_backup` with `BYPASSRLS`. Read the known grant defect first: [BACKUP_ROLE_AUDIT.md](../operations/BACKUP_ROLE_AUDIT.md) (`pg_dump` fails with `permission denied for sequence outbox_ordinal_seq` until the sequence grant is added).
- Key handling plan: [BACKUP_KEY_MANAGEMENT.md](../operations/BACKUP_KEY_MANAGEMENT.md). Off-host copy plan: [BACKUP_OFFHOST_COPY.md](../operations/BACKUP_OFFHOST_COPY.md).
- A pgpass file and a key file outside the repository, readable only by the operator.

## Commands

```
python scripts/ops/backup.py --help
python scripts/ops/restore.py --help
python scripts/ops/restore.py --print-checks
```
Use `--help` for the current flag set, then follow DEP-RB-03 in `docs/DEPLOYMENT.md` for the quiesce and order of steps. The restore step list and the reconcile-only rules are in [RESTORE_RECONCILE_ONLY.md](RESTORE_RECONCILE_ONLY.md). The drill plan is [T25_RECOVERY_DRILL.md](../operations/T25_RECOVERY_DRILL.md).

## Expected

- Backup writes an encrypted dump per database plus a manifest with checksums, versions and per-tenant row counts. Restore refuses a non-empty or same-name target (exit 2) and reports row count or RLS differences (exit 3).

## Verification

- Manifest digest recorded in the operations log. Per-tenant row counts and RLS state match after restore. The evidence of the tooling tests is [backup_restore_evidence.md](../evidence/operational-readiness/backup_restore_evidence.md).

## Recovery

- Never restore over the only copy. On exit 3 stop and investigate. Do not reopen admission before [RECONCILIATION.md](RECONCILIATION.md) and `scripts/ops/reopen_gate.py` pass.

## Known limitations

- No RTO or RPO is claimed. T25 has not been executed.
- The AES path needs `openssl`, which was missing in the writing session, so it was tested only with a fake runner. The PostgreSQL round trip used a test-only cipher that restore refuses by default.
- Temporal and application backups are not a point-in-time pair. Erased data can reappear after a restore (RET-10).

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.
