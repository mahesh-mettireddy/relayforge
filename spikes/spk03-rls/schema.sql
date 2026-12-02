-- SPK-03 spike schema. NOT production code and not a migration.
-- It is a minimal subset of docs/DATA_MODEL.md, limited to the objects needed to prove the
-- role, grant and row-level-security design (DATA-RLS-01..09, DATA-ROL-01..05, A2-01, T06).
-- Roles are created by the test fixture so passwords stay out of this file.
-- Run as the database owner (rf_admin, BYPASSRLS), never as a service role.

CREATE FUNCTION rf_current_tenant() RETURNS uuid LANGUAGE sql STABLE AS
$$ SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid $$;

CREATE TABLE tenants (id uuid PRIMARY KEY, slug text NOT NULL UNIQUE);

CREATE TABLE runs (
  tenant_id uuid NOT NULL REFERENCES tenants(id), id uuid NOT NULL,
  goal text NOT NULL, status text NOT NULL, control_revision bigint NOT NULL DEFAULT 1,
  workflow_id text NOT NULL, pause_requested boolean NOT NULL DEFAULT false, cancel_requested_at timestamptz NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, id));

CREATE TABLE action_proposals (
  tenant_id uuid NOT NULL, id uuid NOT NULL, run_id uuid NOT NULL,
  arguments jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, run_id, id),
  FOREIGN KEY (tenant_id, run_id) REFERENCES runs (tenant_id, id));

CREATE TABLE approvals (
  tenant_id uuid NOT NULL, id uuid NOT NULL, action_id uuid NOT NULL, scope jsonb NOT NULL,
  status text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, id),
  FOREIGN KEY (tenant_id, action_id) REFERENCES action_proposals (tenant_id, id));

CREATE TABLE activations (
  tenant_id uuid NOT NULL, id uuid NOT NULL, manifest jsonb NOT NULL, status text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (tenant_id, id));

CREATE TABLE resource_reservations (
  tenant_id uuid NOT NULL, id uuid NOT NULL, resource_key text NOT NULL, state text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, resource_key));

CREATE TABLE commands (
  tenant_id uuid NOT NULL, id uuid NOT NULL, run_id uuid NOT NULL, command_id uuid NOT NULL,
  command_seq bigint NOT NULL, command_type text NOT NULL,
  state text NOT NULL CHECK (state IN ('PERSISTED','DELIVERED','APPLIED','REJECTED')),
  payload jsonb NOT NULL DEFAULT '{}', delivered_at timestamptz NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, run_id, command_id),
  FOREIGN KEY (tenant_id, run_id) REFERENCES runs (tenant_id, id));

CREATE TABLE outbox (
  tenant_id uuid NOT NULL, id uuid NOT NULL, run_id uuid NULL, ordinal bigint GENERATED ALWAYS AS IDENTITY,
  kind text NOT NULL, workflow_id text NOT NULL, command_id uuid NULL, ref_id uuid NULL,
  payload jsonb NOT NULL DEFAULT '{}' CHECK (pg_column_size(payload) <= 2048),
  state text NOT NULL CHECK (state IN ('PENDING','CLAIMED','DELIVERED')),
  attempt integer NOT NULL DEFAULT 0, next_attempt_at timestamptz NOT NULL DEFAULT now(),
  lease_owner text NULL, lease_expires_at timestamptz NULL, claim_generation bigint NOT NULL DEFAULT 0,
  delivered_at timestamptz NULL, delivery_note text NULL, last_error_code text NULL,
  created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (tenant_id, id));

CREATE TABLE reconcile_queue (
  tenant_id uuid NOT NULL, id uuid NOT NULL, subject_type text NOT NULL, subject_id uuid NOT NULL,
  run_id uuid NULL, due_at timestamptz NOT NULL, attempts integer NOT NULL DEFAULT 0, done_at timestamptz NULL,
  created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (tenant_id, id),
  UNIQUE (tenant_id, subject_type, subject_id));

CREATE TABLE run_events (
  tenant_id uuid NOT NULL, id uuid NOT NULL, run_id uuid NOT NULL, sequence bigint NOT NULL,
  type text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (tenant_id, id));

CREATE TABLE eval_cases (
  tenant_id uuid NOT NULL, id uuid NOT NULL, split text NOT NULL CHECK (split IN ('TRAIN','HOLDOUT')),
  body jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (tenant_id, id));

-- Cross-tenant view for the relay (DATA-RLS-04, DATA-RLS-08): owner privileges, IDs and state only.
CREATE VIEW relay_command_status WITH (security_barrier = true) AS
  SELECT tenant_id, run_id, command_id, state FROM commands;

-- A command may only move forward. rf_relay may only move PERSISTED to DELIVERED, touching state and delivered_at.
CREATE FUNCTION commands_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE rank_old int; rank_new int;
BEGIN
  rank_old := array_position(ARRAY['PERSISTED','DELIVERED','APPLIED','REJECTED'], OLD.state);
  rank_new := array_position(ARRAY['PERSISTED','DELIVERED','APPLIED','REJECTED'], NEW.state);
  IF OLD.state IN ('APPLIED','REJECTED') AND NEW.state <> OLD.state THEN
    RAISE EXCEPTION 'command already resolved' USING ERRCODE = '23514'; END IF;
  IF rank_new < rank_old THEN RAISE EXCEPTION 'command state cannot move backwards' USING ERRCODE = '23514'; END IF;
  IF current_user = 'rf_relay' AND NOT (OLD.state = 'PERSISTED' AND NEW.state = 'DELIVERED') THEN
    RAISE EXCEPTION 'rf_relay may only move PERSISTED to DELIVERED' USING ERRCODE = '42501'; END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER commands_guard BEFORE UPDATE ON commands FOR EACH ROW EXECUTE FUNCTION commands_guard();

-- ---- RLS (DATA-RLS-01, -02) ----
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['runs','action_proposals','approvals','activations','resource_reservations',
                           'commands','outbox','reconcile_queue','run_events','eval_cases'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY tenant_isolation ON %I FOR ALL TO rf_api, rf_worker, rf_relay, rf_grader
                    USING (tenant_id = rf_current_tenant()) WITH CHECK (tenant_id = rf_current_tenant())', t);
  END LOOP;
END $$;
ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenants FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON tenants FOR ALL TO rf_api, rf_worker, rf_relay, rf_grader
  USING (id = rf_current_tenant()) WITH CHECK (id = rf_current_tenant());

-- DATA-RLS-04: the only two cross-tenant policies. Neither table holds business data.
CREATE POLICY relay_discovery ON outbox FOR SELECT TO rf_relay USING (true);
CREATE POLICY relay_delivery ON outbox FOR UPDATE TO rf_relay USING (true) WITH CHECK (true);
CREATE POLICY sweep_discovery ON reconcile_queue FOR SELECT TO rf_worker USING (true);

-- DATA-RLS-07: holdout isolation by role.
CREATE POLICY no_holdout ON eval_cases AS RESTRICTIVE FOR SELECT TO rf_api, rf_worker USING (split <> 'HOLDOUT');

-- ---- grants (DATA-ROL-02, matrix in DATA_MODEL section 7) ----
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO rf_api, rf_worker, rf_relay, rf_grader;
GRANT EXECUTE ON FUNCTION rf_current_tenant() TO rf_api, rf_worker, rf_relay, rf_grader;

GRANT SELECT ON tenants TO rf_api, rf_worker;
GRANT SELECT, INSERT ON runs TO rf_api;
GRANT UPDATE (pause_requested, cancel_requested_at) ON runs TO rf_api;
GRANT SELECT, INSERT, UPDATE ON runs, action_proposals, resource_reservations, approvals TO rf_worker;
GRANT SELECT ON action_proposals, approvals, activations, resource_reservations TO rf_api;
GRANT SELECT, INSERT, UPDATE ON activations TO rf_worker;
GRANT SELECT, INSERT ON commands TO rf_api;
GRANT SELECT, UPDATE (state) ON commands TO rf_worker;
GRANT SELECT (tenant_id, id, run_id, command_id, state), UPDATE (state, delivered_at) ON commands TO rf_relay;
GRANT SELECT ON relay_command_status TO rf_relay;
GRANT INSERT ON outbox TO rf_api;
GRANT SELECT, INSERT ON outbox TO rf_worker;
GRANT SELECT (tenant_id, id, run_id, ordinal, kind, workflow_id, command_id, ref_id, payload, state, attempt,
              next_attempt_at, lease_owner, lease_expires_at, claim_generation, delivered_at, delivery_note, last_error_code)
  ON outbox TO rf_relay;
GRANT UPDATE (state, attempt, next_attempt_at, lease_owner, lease_expires_at, claim_generation, delivered_at,
              delivery_note, last_error_code) ON outbox TO rf_relay;
GRANT INSERT ON reconcile_queue TO rf_api;
GRANT SELECT, INSERT, UPDATE ON reconcile_queue TO rf_worker;
GRANT SELECT, INSERT ON run_events TO rf_api, rf_worker;
GRANT SELECT ON eval_cases TO rf_api, rf_worker, rf_grader;
GRANT INSERT ON eval_cases TO rf_api;
