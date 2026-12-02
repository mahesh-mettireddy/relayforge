# Backup and restore tooling evidence (FEAT-002, TASK-47)

Recorded from real command runs on the Kiro Cloud sandbox. No Docker, no Temporal, no full stack.

## Commands and results

| Command | Result |
|---------|--------|
| `python -m pytest tests/operations -q -rs` (no PostgreSQL on PATH) | 124 passed, 5 skipped. Four skips: `SKIPPED_NO_POSTGRES`. One skip: `SKIPPED_NO_OPENSSL` |
| `RF_PG_BIN=<pgserver 16.2 bin dir> python -m pytest tests/operations -q -rs` | 128 passed, 1 skipped (`SKIPPED_NO_OPENSSL`) |
| `python -m pytest tests/ci -q` | 41 passed, 20 subtests passed |
| `python scripts/ci/check_docs.py` | 0 finding(s) |

PostgreSQL 16.2 native binaries came from the `pgserver` wheel installed outside the repository. The cluster was a disposable temporary directory, unix socket only, run as uid 1000 because `initdb` refuses root.

## What the real PostgreSQL tests verified

- Migrations 0001 to 0003 SQL apply as `rf_admin`, with forced RLS on `tenants` and `outbox`.
- `rf_backup` as migrated cannot dump: `permission denied for sequence outbox_ordinal_seq`. The tool reports it, removes the partial backup set, and leaves nothing behind. Details and the required backend-owner change are in `docs/operations/BACKUP_ROLE_AUDIT.md`.
- With sequence SELECT granted, `backup.py` produced a manifest whose per-tenant counts (2 tenants, outbox 2 and 1 rows) and outbox watermark (max ordinal 3) matched the data.
- `restore.py` restored into a new database. Counts matched the manifest, RLS was enabled and forced, the identity sequence continued at 4 and not at 1, `rf_backup` could read and could not delete, and a second restore into the now non-empty database was refused with no change.
- A truncated backup file was refused before any database was created.
- A role that owns objects but is not on the name deny list was refused through the catalog check.
- All ten post-restore SQL checks in `scripts/ops/reconcile_sql.py` run without error against the restored schema.

## Not verified

- Encryption with openssl: no `openssl` binary in the sandbox, so the AES path was exercised only through a fake runner. The PostgreSQL round trip used the test-only cipher. Marked `SKIPPED_NO_OPENSSL`.
- The T25 drill: NOT EXECUTED. No RTO or RPO was measured or is claimed.
- Temporal databases: the Temporal restore path was tested with fakes only. No Temporal schema or server was available.
- Reconcile-only worker behaviour (no write adapter call possible): depends on SPK-02 and T25, not tested here.
- Behaviour on the pinned `postgres:16.6` image: only 16.2 binaries were available.

## Addendum after round A reviews

Changes and tests are listed in [REVIEW_RESPONSE.md](../../operations/REVIEW_RESPONSE.md). With `RF_PG_BIN` set to the pgserver 16.2 binaries, `python -m pytest tests/operations tests/ci -q` gave 264 passed and 1 skipped (`SKIPPED_NO_OPENSSL`). The new real PostgreSQL cases cover a target holding only a function, an enum or a large object, a restoring role that is or is not a member of `rf_admin`, and a restore as the cluster superuser. Still not verified: the encrypted round trip, `postgres:16.6`, the Temporal restore path and any reconcile-only mode.
