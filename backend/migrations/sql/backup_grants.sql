-- Read-only grants of the backup role rf_backup (DATA-ROL-01, RF-B06). Idempotent. Run as rf_admin.
-- Used by revision 0004 and by an operator who creates rf_backup after the migration:
--   psql -U rf_admin -d relayforge -v ON_ERROR_STOP=1 -f backend/migrations/sql/backup_grants.sql
--
-- What a logical dump needs, and nothing more:
--   * USAGE on the schema, SELECT on every table, SELECT on every sequence (pg_dump reads sequence state).
--   * Default privileges so tables and sequences added by later revisions are covered without a rerun.
--   * BYPASSRLS on the role itself. Every tenant table has FORCE ROW LEVEL SECURITY. pg_dump runs with
--     row_security = off, which makes a role without BYPASSRLS fail ("query would be affected by row-level
--     security policy"). With --enable-row-security the same role dumps zero rows, silently. BYPASSRLS needs a
--     superuser, so the deployment bootstrap sets it (deploy/postgres/01-roles.sh); this file never does.
-- Not granted: superuser, ownership, INSERT, UPDATE, DELETE, TRUNCATE, pg_read_all_data, membership in rf_admin.
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rf_backup') THEN
    RAISE WARNING 'rf_backup does not exist: no backup grants were made. Create the role, then rerun backup_grants.sql as rf_admin.';
  ELSE
    GRANT USAGE ON SCHEMA public TO rf_backup;
    GRANT SELECT ON ALL TABLES IN SCHEMA public TO rf_backup;
    GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO rf_backup;
    ALTER DEFAULT PRIVILEGES FOR ROLE rf_admin IN SCHEMA public GRANT SELECT ON TABLES TO rf_backup;
    ALTER DEFAULT PRIVILEGES FOR ROLE rf_admin IN SCHEMA public GRANT SELECT ON SEQUENCES TO rf_backup;
  END IF;
END
$$;
