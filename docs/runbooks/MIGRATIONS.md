# Application database migrations (DEPLOYMENT section 6, DATA-MIG-02)

Part of the [runbook index](README.md). Written from `docs/DEPLOYMENT.md` and read-only checks of `deploy/`. Placeholders in angle brackets are filled from the deployment, never from this document.

## Preconditions

- `postgres` healthy and the `relayforge` database exists (created by `deploy/postgres/01-roles.sh`).
- A backup exists for any destructive migration, with its identifier in the release record, see [BACKUP_RESTORE.md](BACKUP_RESTORE.md).
- The migration DSN uses the owner role `rf_admin`. It is supplied through `RELAYFORGE_MIGRATE_DSN`, never on a command line that is logged.

## Commands

```
docker compose -f deploy/compose/compose.yml --profile app run --rm migrate
docker compose -f deploy/compose/compose.yml logs migrate
```
The job applies all Alembic revisions under `backend/migrations/versions` while holding a PostgreSQL advisory lock, then exits (`backend/src/relayforge/entrypoints/migrate.py`).

## Expected

- Exit code 0 means the schema is at head. Exit code 2 means `RELAYFORGE_MIGRATE_DSN` is not set. Services that depend on `migrate` start only after it exits 0.

## Verification

- As a role that can read the catalog: `SELECT version_num FROM alembic_version;` equals the head revision in `backend/migrations/versions`.
- RLS is enabled and forced on every tenant table: run the `rls_enabled_and_forced` check from `scripts/ops/reconcile_sql.py`, expected no rows.
- Role grants match [BACKUP_ROLE_AUDIT.md](../operations/BACKUP_ROLE_AUDIT.md), including the known `rf_backup` sequence gap.

## Recovery

- Do not retry in a loop. A failed migration leaves the application services unstarted (DEPLOYMENT section 6).
- If the failure left a half-applied schema, restore from the backup taken before it ([BACKUP_RESTORE.md](BACKUP_RESTORE.md)) and follow [ROLL_FORWARD_ROLLBACK.md](ROLL_FORWARD_ROLLBACK.md).

## Known limitations

- In `deploy/compose/compose.yml` the `migrate` service sets no `RELAYFORGE_MIGRATE_DSN` and mounts no database secret, so `relayforge.entrypoints.migrate` exits with code 2 as the file stands. Fixing that is a change to `deploy/`, which is outside this session's scope.
- Migrations were exercised by the test suites under `tests/security` against a native PostgreSQL in other sessions, not through this Compose job.

## Exercised

NO. Not run against a live stack. Commands and file references were checked statically by `scripts/ops/check_runbooks.py` (paths exist, compose services and profiles exist in `deploy/compose/compose.yml`). No Docker was available.
