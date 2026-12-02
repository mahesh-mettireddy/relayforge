# rf_backup role proposal for the Principal Crew

Status: proposal. `backend/migrations` is not edited here. Finding A2 stays OPEN until a revision containing this SQL is merged, CI runs it, and a dump as `rf_backup` passes on the pinned `postgres:16.6-bookworm` image. Background: `docs/operations/BACKUP_ROLE_AUDIT.md`.

The SQL below is also committed as files under `docs/operations/backup_role/`. `tests/operations/test_backup_role_proposal.py` applies those files to a scratch PostgreSQL (native binaries via `RF_PG_BIN`, otherwise SKIPPED_NO_POSTGRES) after the SQL of revisions 0001 to 0003, then runs `pg_dump` as `rf_backup`. It checks that the text below equals the files. It was run on PostgreSQL 16 binaries, not on the pinned image.

## Why the current grants fail

1. `GRANT SELECT ON ALL TABLES` does not cover sequences, and `pg_dump` reads `outbox_ordinal_seq`.
2. Every table with `tenant_id`, and `tenants`, has `ENABLE` and `FORCE ROW LEVEL SECURITY`. A role that is not exempt sees zero rows, and `pg_dump` (which sets `row_security = off`) refuses to run.
3. Tables and sequences added later are not readable without a new grant.

## Step 1: role creation (deployment bootstrap, superuser)

Pick one variant. Both: no password in SQL, set the credential through the secret store.

Variant A (recommended). `BYPASSRLS` exempts the role from forced RLS, so the unchanged backup tool and a plain `pg_dump` work. Creating a `BYPASSRLS` role needs a superuser, so this cannot live in a migration run by `rf_admin`.

```sql
CREATE ROLE rf_backup LOGIN NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;
```

Variant B. No `BYPASSRLS` (suits a managed database where no superuser exists). Use `NOLOGIN` and add a login role that is a member, or `LOGIN` directly.

```sql
CREATE ROLE rf_backup LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION;
```

Variant B costs: each RLS table needs a `rf_backup_read` SELECT policy (Step 3), and `pg_dump` must be called with `--enable-row-security`. `scripts/ops/backup.py` currently refuses a role without `BYPASSRLS`, so B also needs a change in the backup tool, which is not made here. The policy is `USING (true)` for one named role, so it exposes all tenants to that role, the same as A. Do not combine B with `pg_read_all_data` as a substitute: that role does not bypass RLS.

## Step 2: grants (new Alembic revision, run as rf_admin)

`docs/operations/backup_role/rf_backup_grants.sql`

```sql
-- Proposed addition for a new Alembic revision (run as rf_admin, the owner of the public schema).
-- Applies to both role variants in docs/operations/BACKUP_ROLE_PROPOSAL.md. Idempotent.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rf_backup') THEN
    RAISE EXCEPTION 'rf_backup does not exist, run the deployment bootstrap first';
  END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO rf_backup;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO rf_backup;
GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO rf_backup;  -- includes outbox_ordinal_seq
ALTER DEFAULT PRIVILEGES FOR ROLE rf_admin IN SCHEMA public GRANT SELECT ON TABLES TO rf_backup;
ALTER DEFAULT PRIVILEGES FOR ROLE rf_admin IN SCHEMA public GRANT SELECT ON SEQUENCES TO rf_backup;
```

The revision fails loudly when the role is missing instead of silently granting nothing (audit finding 3). That makes the order bootstrap, then migrate, mandatory. The owner must decide whether that is acceptable for scratch databases.

## Step 3: policies (variant B only)

`docs/operations/backup_role/rf_backup_rls_policies.sql`

```sql
-- Variant B only (rf_backup is NOBYPASSRLS). Run as rf_admin after rf_backup_grants.sql.
-- Every table has ENABLE and FORCE ROW LEVEL SECURITY, so without BYPASSRLS the role needs its own SELECT policy.
-- The policy is SELECT only and names only rf_backup. It must be re-run by each later revision that adds a table
-- with row level security (the loop covers every such table that has no rf_backup_read policy yet).
DO $$
DECLARE t text;
BEGIN
  FOR t IN SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND c.relrowsecurity
             AND NOT EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid AND p.polname = 'rf_backup_read')
           ORDER BY c.relname LOOP
    EXECUTE format('CREATE POLICY rf_backup_read ON public.%I FOR SELECT TO rf_backup USING (true)', t);
  END LOOP;
END
$$;
```

## What the test shows

- Variant A: dump fails before the grants, succeeds after, a second run of the SQL is harmless, a later table and sequence are readable through default privileges, and `rf_backup` has no INSERT, UPDATE or DELETE on `tenants`.
- Variant B: after the grants alone `rf_backup` reads 0 rows and the dump fails. After the policies a plain dump is still refused, and a dump with `--enable-row-security` contains every tenant row. `DELETE` is refused.

## Remaining for the Principal Crew

Add the revision, add the equivalent check to `tests/security`, decide A or B, and run it in the PostgreSQL job of `ci-security.yml` on the pinned image. A2 stays OPEN until then.
