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

- Never restore over the only copy. On exit 3 stop and investigate. Do not reopen admission before [RECONCILIATION.md](RECONCILIATION.md) is done and `scripts/ops/reopen_gate.py` (an advisory record check, not an enforcement point) passes.

## Known limitations

- Plaintext dumps are staged in a private 0700 directory under `TMPDIR`, outside the backup target, and removed on exit. A SIGKILL or power loss can leave a `rf-ops-staging-*` directory there. Point `TMPDIR` at encrypted local storage and sweep leftovers after a crash.
- Restore requires `--expected-manifest-sha256` from the off-host record (`--allow-unpinned-manifest` is for a drill on a set just created). For the openssl cipher the manifest is also authenticated by `manifest.json.hmac`, keyed from the backup key file.
- Expiry is enforced by `scripts/ops/expire_backups.py` (dry run by default, `--delete --i-understand-destructive` to destroy). Nothing schedules it, and it cannot reach off-host copies. Without a scheduled run, RET-09 expiry enforcement is not met.
- A set must hold app, temporal and temporal_visibility unless `--partial` was given at backup time. Temporal dumps need a dedicated read-only role: `temporal` and `temporal_schema` are refused. The bootstrap does not create that role yet.
- Network hosts default to `sslmode=verify-full`. Pass `--sslmode` to change it.

- No RTO or RPO is claimed. T25 has not been executed.
- The AES path needs `openssl`, which was missing in the writing session, so it was tested only with a fake runner. The PostgreSQL round trip used a test-only cipher that restore refuses by default.
- Temporal and application backups are not a point-in-time pair. Erased data can reappear after a restore (RET-10).

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.
