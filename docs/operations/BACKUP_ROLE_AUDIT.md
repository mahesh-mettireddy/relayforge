# rf_backup grant audit (TASK-47, DATA-ROL-01)

Status: the grants shipped in revision 0003 are INCOMPLETE. A `pg_dump` as `rf_backup` fails on a freshly migrated database. The backend owner must change migration code. This task is not allowed to edit migrations, so the exact changes are below.

## What was checked

Sources: `backend/migrations/versions/0003_rls_roles_grants.py` (function `_apply_grants`, last block), `backend/migrations/sql/0003_rls.sql`, `docs/DATA_MODEL.md` DATA-ROL-01, `docs/DEPLOYMENT.md` DEP-RB-03 step 1.

Method: a disposable PostgreSQL 16.2 cluster (native binaries, unix socket, temporary directory). `rf_admin` (owner, `BYPASSRLS`, `CREATEDB`, not superuser), the four service roles and `rf_backup` (`LOGIN`, `BYPASSRLS`, not superuser) were created first, as the bootstrap does. SQL files 0001, 0002 and 0003 were applied as `rf_admin`. The `REVOKE ... FROM PUBLIC` statements and the `rf_backup` block of `_apply_grants` were then applied by hand, because Alembic is not installed in this sandbox. The per-service grant matrix was not applied, since it does not affect `rf_backup`. The automated version of this check is `tests/operations/test_backup_restore_pg.py::test_grants_as_migrated_decide_whether_rf_backup_can_dump`. It is SKIPPED when native PostgreSQL binaries are absent.

## Findings

| # | Finding | Evidence | Verdict |
|---|---------|----------|---------|
| 1 | `GRANT SELECT ON ALL TABLES IN SCHEMA public` does not cover sequences. The schema has one sequence, `outbox_ordinal_seq` (identity column `outbox.ordinal`). `pg_dump` reads every sequence, so the dump aborts. | `pg_dump: error: query failed: ERROR: permission denied for sequence outbox_ordinal_seq`. After `GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO rf_backup` the dump exits 0. | DEFECT |
| 2 | No default privileges. Any table or sequence created by a later revision is unreadable by `rf_backup` until the grant is run again. | A table created by `rf_admin` after the grants gave `permission denied for table` for `rf_backup`. With `ALTER DEFAULT PRIVILEGES FOR ROLE rf_admin` in place, a new table and a new sequence were readable. | GAP |
| 3 | The block is wrapped in `IF EXISTS (... rolname = 'rf_backup')`. If the deployment bootstrap creates `rf_backup` after the migration job runs, no grant is made and nothing reports it. | Code reading, lines of the final `op.execute` in `_apply_grants`. | GAP (ordering) |
| 4 | Read only. `rf_backup` has no INSERT or UPDATE on `tenants`, and `DELETE FROM tenants` is refused. | `has_table_privilege` false for INSERT and UPDATE, DELETE failed. | OK |
| 5 | `BYPASSRLS` is required and is not created by the migration (it needs a superuser). RLS is enabled and forced on every `tenant_id` table, so a dump by a role without `BYPASSRLS` fails. | `relrowsecurity` and `relforcerowsecurity` true on `tenants` and `outbox`. The backup tool refuses a role without `BYPASSRLS`. | OK, bootstrap duty |
| 6 | Schema `USAGE` and `SELECT` on `alembic_version` (a table, so covered by `ALL TABLES`) are present. `EXECUTE` on `rf_current_tenant()` is revoked from PUBLIC and is not needed by `pg_dump`. | Dump succeeds after finding 1 is fixed. | OK |
| 7 | The migration grants nothing on the Temporal databases. They are separate databases with separate roles (DATA-ROL-01). | `0003` only touches `public` of the application database. | Operator duty, see below |

## Required backend-owner changes

Pick one of A or B. B is simpler and also covers findings 1, 2 and 6 for future revisions. Both were run by hand on PostgreSQL 16.2 binaries by the authors and by an independent reviewer (B-01). Neither has a committed test, and neither was run on the pinned `postgres:16.6-bookworm` image (no Docker was available), so the wording "verified" applies to 16.2 only.

A. In `_apply_grants`, replace the final block, and add a revision-independent fallback:

```sql
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rf_backup') THEN
    RAISE WARNING 'rf_backup does not exist, run the grant bootstrap after creating it';
  ELSE
    GRANT USAGE ON SCHEMA public TO rf_backup;
    GRANT SELECT ON ALL TABLES IN SCHEMA public TO rf_backup;
    GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO rf_backup;
    ALTER DEFAULT PRIVILEGES FOR ROLE rf_admin IN SCHEMA public GRANT SELECT ON TABLES TO rf_backup;
    ALTER DEFAULT PRIVILEGES FOR ROLE rf_admin IN SCHEMA public GRANT SELECT ON SEQUENCES TO rf_backup;
  END IF;
END
$$;
```

B. In the deployment bootstrap, after creating the role as a superuser:

```sql
CREATE ROLE rf_backup LOGIN NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE;
GRANT pg_read_all_data TO rf_backup;
```

`pg_read_all_data` gives SELECT on all current and future tables, views and sequences and USAGE on schemas. It does not bypass RLS, so `BYPASSRLS` stays necessary. Observed on 16.2: dump exit 0, a table created afterwards is readable, `UPDATE` privilege on `tenants` is false.

Also add a check to `tests/security` (backend owner) that a dump as `rf_backup` succeeds on a migrated database. The check in this repository's `tests/operations` covers it only where PostgreSQL binaries exist.

## Operator duties outside the migration

- Create `rf_backup` with its own credential (separate from every service credential), reachable only from the backup host.
- For `temporal` and `temporal_visibility`, create a separate read-only role (for example `GRANT pg_read_all_data`). It must not own objects and must not be the Temporal service role. Pass it as `--temporal-user`.
- Restore needs a role that can create the target database and can `SET ROLE rf_admin` (the dump records `rf_admin` as owner). Use `rf_admin` itself under the break-glass procedure, or a dedicated role that is a member of `rf_admin` with `CREATEDB` and `BYPASSRLS`. The restore tool refuses the four service roles and `rf_backup`. Observed on 16.2: a restore by a role without that membership fails with `must be able to SET ROLE "rf_admin"`.
- Roles must exist in the cluster before restore (policies and grants name them). Recreate them from the bootstrap, not from the dump. `restore.py` checks that `rf_admin` exists and that the restoring role can use it before it creates a database, and creates the application database with `OWNER rf_admin` so a member role can restore. The restoring role also needs `CREATEDB` and `BYPASSRLS` (row counts read under RLS are zero otherwise).

## What this audit does not show

It does not show behaviour on the pinned `postgres:16.6` image, only on 16.2 binaries. It did not run the Python grant matrix for the four service roles.
