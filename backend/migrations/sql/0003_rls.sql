-- RelayForge production schema, revision 0003: roles, tenant helper, row level security.
-- Source: docs/DATA_MODEL.md DATA-RLS-01..09, DATA-ROL-01. Grants are applied by the Python part of this revision.
-- Passwords are never set here. Deployment bootstrap creates the roles with their own secrets first
-- (DATA-ROL-03). Roles that are missing are created without a password so the migration is runnable
-- in a scratch database, and they cannot log in with a password until the bootstrap sets one.

DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['rf_api','rf_worker','rf_relay','rf_grader'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('CREATE ROLE %I LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE', r);
    END IF;
  END LOOP;
END
$$;

-- DATA-RLS-02: unset or empty setting gives NULL, so no row matches and no insert passes.
-- A malformed value raises, which also fails closed.
CREATE FUNCTION rf_current_tenant() RETURNS uuid LANGUAGE sql STABLE AS
$$ SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid $$;

-- DATA-RLS-01: ENABLE and FORCE on every table that has tenant_id, plus tenants.
-- DATA-RLS-02: the standard policy. audit_events gets separate INSERT and SELECT policies (DATA-RLS-06).
DO $$
DECLARE t text;
BEGIN
  FOR t IN SELECT c.table_name FROM information_schema.columns c
           JOIN information_schema.tables tb ON tb.table_schema = c.table_schema AND tb.table_name = c.table_name
           WHERE c.table_schema = 'public' AND c.column_name = 'tenant_id' AND tb.table_type = 'BASE TABLE'
           ORDER BY c.table_name LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    IF t = 'audit_events' THEN
      EXECUTE 'CREATE POLICY audit_insert ON audit_events FOR INSERT TO rf_api, rf_worker
               WITH CHECK (tenant_id = rf_current_tenant())';
      EXECUTE 'CREATE POLICY audit_select ON audit_events FOR SELECT TO rf_api, rf_worker
               USING (tenant_id = rf_current_tenant())';
    ELSE
      EXECUTE format('CREATE POLICY tenant_isolation ON %I FOR ALL TO rf_api, rf_worker, rf_relay, rf_grader
                      USING (tenant_id = rf_current_tenant()) WITH CHECK (tenant_id = rf_current_tenant())', t);
    END IF;
  END LOOP;
END
$$;

ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenants FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON tenants FOR ALL TO rf_api, rf_worker, rf_relay, rf_grader
  USING (id = rf_current_tenant()) WITH CHECK (id = rf_current_tenant());

-- DATA-RLS-05: identity lookup before the tenant is known. The two settings are transaction-local and
-- set only by the identity middleware after token verification.
CREATE POLICY identity_lookup ON principals FOR SELECT TO rf_api
  USING (issuer = current_setting('app.issuer', true) AND subject = current_setting('app.subject', true));
CREATE POLICY identity_lookup ON memberships FOR SELECT TO rf_api
  USING (EXISTS (SELECT 1 FROM principals p
                 WHERE p.tenant_id = memberships.tenant_id AND p.id = memberships.principal_id
                   AND p.issuer = current_setting('app.issuer', true)
                   AND p.subject = current_setting('app.subject', true)));
CREATE POLICY identity_lookup ON tenants FOR SELECT TO rf_api
  USING (EXISTS (SELECT 1 FROM principals p
                 WHERE p.tenant_id = tenants.id
                   AND p.issuer = current_setting('app.issuer', true)
                   AND p.subject = current_setting('app.subject', true)));

-- DATA-RLS-04: the only two cross-tenant policies. Neither table holds business data.
CREATE POLICY relay_discovery ON outbox FOR SELECT TO rf_relay USING (true);
CREATE POLICY relay_delivery ON outbox FOR UPDATE TO rf_relay USING (true) WITH CHECK (true);
CREATE POLICY sweep_discovery ON reconcile_queue FOR SELECT TO rf_worker USING (true);

-- DATA-RLS-07: holdout isolation by role, not by setting.
CREATE POLICY no_holdout ON eval_cases AS RESTRICTIVE FOR SELECT TO rf_api, rf_worker
  USING (split <> 'HOLDOUT');

-- DATA-RLS-04, DATA-RLS-08: the only security-barrier view. Owned by rf_admin (BYPASSRLS), IDs and state only.
CREATE VIEW relay_command_status WITH (security_barrier = true) AS
  SELECT tenant_id, run_id, command_id, state FROM commands;
