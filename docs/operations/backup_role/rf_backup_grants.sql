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
