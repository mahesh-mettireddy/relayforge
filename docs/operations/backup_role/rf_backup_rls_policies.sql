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
