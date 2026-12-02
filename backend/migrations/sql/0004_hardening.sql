-- RelayForge production schema, revision 0004: hardening found by the integration and design reviews.
-- RF-B01 (A-03): budget_reservations, a keyed ledger so a retried reserve or settle changes the budget once.
-- B-06: an empty identity setting never matches an empty issuer or subject.
-- B-07: outbox workflow_id, payload and delivery_note are limited to identifiers, numbers and codes.
-- V2-N01: approvals.status moves only along the STM-P graph, by the named role, with a matching checker decision.
-- V2-N02: action_proposals content is immutable after insert.
-- B-11: retention_jobs gets the state PARTIAL for an erasure that cannot be called VERIFIED.
-- Grants of the backup role are in backup_grants.sql, which this revision runs and an operator can rerun.
-- Trigger functions run with the privileges of the caller (no SECURITY DEFINER, DATA-RLS-08).

-- ---------------------------------------------------------------- RF-B01 budget_reservations (DSP-13)
CREATE TABLE budget_reservations (
  tenant_id uuid NOT NULL REFERENCES tenants (id),
  run_id uuid NOT NULL,
  reservation_key text NOT NULL CHECK (reservation_key ~ '^[A-Za-z0-9][A-Za-z0-9:_.-]{0,199}$'),
  kind text NOT NULL CHECK (kind IN ('TOKENS','COST','WALL_TIME_MS','STEPS','MODEL_CALLS','TOOL_CALLS','RETRIES','OUTPUT_BYTES')),
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  amount numeric(38,12) NOT NULL CHECK (amount >= 0),
  state text NOT NULL CHECK (state IN ('RESERVED','SETTLED')),
  charged numeric(38,12) NULL CHECK (charged >= 0),
  unknown_usage boolean NOT NULL DEFAULT false,
  settled_at timestamptz NULL,
  PRIMARY KEY (tenant_id, run_id, reservation_key, kind),
  CHECK ((state = 'SETTLED') = (charged IS NOT NULL AND settled_at IS NOT NULL)),
  CHECK (NOT unknown_usage OR state = 'SETTLED'),
  FOREIGN KEY (tenant_id, run_id, kind) REFERENCES run_budgets (tenant_id, run_id, kind));
CREATE INDEX budget_reservations_open_idx ON budget_reservations (tenant_id, run_id) WHERE state = 'RESERVED';

ALTER TABLE budget_reservations ENABLE ROW LEVEL SECURITY;
ALTER TABLE budget_reservations FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON budget_reservations FOR ALL TO rf_api, rf_worker, rf_relay, rf_grader
  USING (tenant_id = rf_current_tenant()) WITH CHECK (tenant_id = rf_current_tenant());

-- A reservation settles once. After SETTLED the row is final, and only the settlement columns ever change.
CREATE TRIGGER budget_reservations_restrict BEFORE UPDATE OR DELETE ON budget_reservations
  FOR EACH ROW EXECUTE FUNCTION rf_restrict_update('state,charged,unknown_usage,settled_at,updated_at', 'state', 'RESERVED');

-- ---------------------------------------------------------------- B-06 identity lookup
-- A pooled connection that reused a transaction shows '' (not NULL) for a setting that an earlier transaction set.
ALTER TABLE principals ADD CONSTRAINT principals_identity_nonempty CHECK (issuer <> '' AND subject <> '');
DROP POLICY identity_lookup ON principals;
DROP POLICY identity_lookup ON memberships;
DROP POLICY identity_lookup ON tenants;
CREATE POLICY identity_lookup ON principals FOR SELECT TO rf_api
  USING (issuer = NULLIF(current_setting('app.issuer', true), '')
         AND subject = NULLIF(current_setting('app.subject', true), ''));
CREATE POLICY identity_lookup ON memberships FOR SELECT TO rf_api
  USING (EXISTS (SELECT 1 FROM principals p
                 WHERE p.tenant_id = memberships.tenant_id AND p.id = memberships.principal_id
                   AND p.issuer = NULLIF(current_setting('app.issuer', true), '')
                   AND p.subject = NULLIF(current_setting('app.subject', true), '')));
CREATE POLICY identity_lookup ON tenants FOR SELECT TO rf_api
  USING (EXISTS (SELECT 1 FROM principals p
                 WHERE p.tenant_id = tenants.id
                   AND p.issuer = NULLIF(current_setting('app.issuer', true), '')
                   AND p.subject = NULLIF(current_setting('app.subject', true), '')));

-- ---------------------------------------------------------------- B-07 outbox is read across tenants by rf_relay
-- Whatever rf_api or rf_worker writes here is visible to the relay of every tenant, so it carries IDs, numbers
-- and codes only (DATA-GEN-12, DATA-RLS-04).
ALTER TABLE outbox
  ADD CONSTRAINT outbox_workflow_id_shape CHECK (workflow_id ~ '^[A-Za-z0-9][A-Za-z0-9:_.-]{0,199}$'),
  ADD CONSTRAINT outbox_payload_shape CHECK (
    jsonb_typeof(payload) = 'object'
    AND (payload - ARRAY['watermark','decision','approval_revision']) = '{}'::jsonb
    AND (NOT payload ? 'watermark' OR jsonb_typeof(payload -> 'watermark') = 'number')
    AND (NOT payload ? 'approval_revision' OR jsonb_typeof(payload -> 'approval_revision') = 'number')
    AND (NOT payload ? 'decision'
         OR payload ->> 'decision' IN ('APPROVE','REJECT','REVOKE','EXPIRE','INVALIDATE'))),
  ADD CONSTRAINT outbox_delivery_note_code CHECK (delivery_note IS NULL OR delivery_note ~ '^[A-Z][A-Z0-9_]{0,63}$');

-- ---------------------------------------------------------------- V2-N01 approvals
-- Columns other than the decision outcome never change after insert (action_hash, bound_resources, maker, scope...).
CREATE TRIGGER approvals_restrict BEFORE UPDATE ON approvals
  FOR EACH ROW EXECUTE FUNCTION rf_restrict_update('status,reason_code,consumed_logical_action_id,consumed_at,revision,updated_at');

-- Immediate part: legal moves and the role that may make them (LLD STM-P-02..10).
CREATE FUNCTION rf_approval_transition_guard() RETURNS trigger LANGUAGE plpgsql AS
$$
BEGIN
  IF NEW.status IS NOT DISTINCT FROM OLD.status THEN
    IF NEW.consumed_logical_action_id IS DISTINCT FROM OLD.consumed_logical_action_id
       OR NEW.consumed_at IS DISTINCT FROM OLD.consumed_at THEN
      RAISE EXCEPTION 'consumption columns change only with the move to CONSUMED' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
  END IF;
  IF NOT ((OLD.status = 'PENDING' AND NEW.status IN ('APPROVED','REJECTED','EXPIRED','REVOKED'))
       OR (OLD.status = 'APPROVED' AND NEW.status IN ('CONSUMED','EXPIRED','REVOKED'))
       OR (OLD.status = 'CONSUMED' AND NEW.status IN ('EXPIRED','REVOKED'))) THEN
    RAISE EXCEPTION 'approval status % to % is not a legal move', OLD.status, NEW.status USING ERRCODE = '23514';
  END IF;
  IF current_user = 'rf_worker' AND NEW.status IN ('APPROVED','REJECTED') THEN
    RAISE EXCEPTION 'only the API decides an approval' USING ERRCODE = '42501';
  END IF;
  IF current_user = 'rf_api' AND NEW.status = 'CONSUMED' THEN
    RAISE EXCEPTION 'only the worker consumes an approval' USING ERRCODE = '42501';
  END IF;
  IF NEW.status = 'CONSUMED' AND (NEW.consumed_logical_action_id IS DISTINCT FROM OLD.action_id
                                  OR NEW.consumed_at IS NULL) THEN
    RAISE EXCEPTION 'consuming an approval binds its own logical action' USING ERRCODE = '23514';
  END IF;
  IF NEW.status <> 'CONSUMED' AND (NEW.consumed_logical_action_id IS DISTINCT FROM OLD.consumed_logical_action_id
                                   OR NEW.consumed_at IS DISTINCT FROM OLD.consumed_at) THEN
    RAISE EXCEPTION 'consumption columns change only with the move to CONSUMED' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER approvals_transition_guard BEFORE UPDATE ON approvals
  FOR EACH ROW EXECUTE FUNCTION rf_approval_transition_guard();

-- Deferred part: at commit, the decision row of the same transaction proves the move. The decision row is
-- written after the status update by the repository, so the check cannot run per statement.
CREATE FUNCTION rf_approval_decision_guard() RETURNS trigger LANGUAGE plpgsql AS
$$
BEGIN
  IF NOT EXISTS (
       SELECT 1 FROM approval_decisions d
       WHERE d.tenant_id = NEW.tenant_id AND d.approval_id = NEW.id
         AND d.expected_approval_revision = OLD.revision
         AND d.bound_action_hash = OLD.action_hash
         AND d.maker_principal_id = OLD.maker_principal_id
         AND CASE NEW.status
               WHEN 'APPROVED' THEN d.decision = 'APPROVE' AND d.actor_kind = 'HUMAN'
                                    AND d.actor_principal_id <> OLD.maker_principal_id
               WHEN 'REJECTED' THEN d.decision = 'REJECT' AND d.actor_kind = 'HUMAN'
                                    AND d.actor_principal_id <> OLD.maker_principal_id
               WHEN 'REVOKED' THEN d.decision IN ('REVOKE','INVALIDATE')
               WHEN 'EXPIRED' THEN d.decision = 'EXPIRE'
               ELSE false
             END) THEN
    RAISE EXCEPTION 'approval % moved to % without a matching decision row', NEW.id, NEW.status
      USING ERRCODE = '23514';
  END IF;
  RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER approvals_decision_guard AFTER UPDATE OF status ON approvals
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
  WHEN (OLD.status IS DISTINCT FROM NEW.status AND NEW.status <> 'CONSUMED')
  EXECUTE FUNCTION rf_approval_decision_guard();

-- ---------------------------------------------------------------- RF-B05 (B-11) erasure outcome
-- An erasure ends PARTIAL, never VERIFIED: the database scope is verified empty, retained tables and external stores
-- (Temporal history, backups) are named in the audit row and not erased. See retention/plan.py ERASURE_RETAINED.
ALTER TABLE retention_jobs DROP CONSTRAINT retention_jobs_state_check;
ALTER TABLE retention_jobs ADD CONSTRAINT retention_jobs_state_check
  CHECK (state IN ('SCHEDULED','RUNNING','VERIFIED','FAILED','PARTIAL'));

-- ---------------------------------------------------------------- V2-N02 action_proposals
-- What was proposed, and so what an approval binds, never changes. Only the lifecycle columns move.
CREATE TRIGGER action_proposals_freeze BEFORE UPDATE ON action_proposals
  FOR EACH ROW EXECUTE FUNCTION rf_restrict_update('status,status_reason,resolution_basis,updated_at,revision');

-- ---------------------------------------------------------------- RF-B09 recovery_mode (DEP-RB-03 step 4)
-- Reconcile-only mode after a restore. The dispatch store reads it inside every claim transaction and fails closed
-- while the table or the platform row is missing. Column names and the two partial unique indexes are the interface
-- that Package A (dispatch store, tests/reliability/dispatch) asked for.
-- Privileges: rf_worker (claims) and rf_api (admission) read ONLY the columns tenant_id, state and revision, and only the
-- platform row and the row of their current tenant (row level security, policy recovery_scope). Operator identifiers,
-- backup identifiers, reasons and report hashes are visible to rf_admin only, so one tenant never learns another
-- tenant's recovery state or evidence (DATA-RLS-01, DATA-RLS-02, SEC least privilege). rf_relay does not read: it publishes
-- outbox rows and never dispatches, and DEP-RB-03 keeps it stopped during recovery. No service role writes: only the
-- operator role rf_admin enters and leaves the mode, so a compromised worker or API cannot lift the safeguard.
-- The interface for the dispatch store is: SELECT state FROM recovery_mode WHERE tenant_id IS NULL OR tenant_id = rf_current_tenant()
-- inside the claim transaction (the policy already applies the same filter, so an unfiltered SELECT of the granted columns
-- returns exactly those rows). No SECURITY DEFINER function is needed (DATA-RLS-08).
CREATE TABLE recovery_mode (
  id uuid PRIMARY KEY,
  tenant_id uuid NULL REFERENCES tenants (id),            -- NULL is the platform row
  state text NOT NULL CHECK (state IN ('NORMAL','RECONCILE_ONLY')),
  entered_at timestamptz NULL, entered_by text NULL, backup_id text NULL, reason text NULL,
  left_at timestamptz NULL, left_authorized_by text NULL, report_sha256 bytea NULL,
  revision bigint NOT NULL DEFAULT 1 CHECK (revision >= 1),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK ((state = 'RECONCILE_ONLY') = (entered_at IS NOT NULL AND entered_by IS NOT NULL AND backup_id IS NOT NULL)));
CREATE UNIQUE INDEX recovery_mode_platform_uq ON recovery_mode ((true)) WHERE tenant_id IS NULL;
CREATE UNIQUE INDEX recovery_mode_tenant_uq ON recovery_mode (tenant_id) WHERE tenant_id IS NOT NULL;

-- Append-only history: who (database role and the operator named by the caller), when, why, and the evidence.
CREATE TABLE recovery_mode_events (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  recovery_mode_id uuid NOT NULL,
  tenant_id uuid NULL,
  event text NOT NULL CHECK (event IN ('SEED','ENTER','LEAVE','REVISE')),
  from_state text NULL CHECK (from_state IN ('NORMAL','RECONCILE_ONLY')),
  to_state text NOT NULL CHECK (to_state IN ('NORMAL','RECONCILE_ONLY')),
  db_role text NOT NULL DEFAULT session_user,
  actor text NULL,                       -- entered_by on ENTER, left_authorized_by on LEAVE
  backup_id text NULL, reason text NULL, report_sha256 bytea NULL,
  revision bigint NOT NULL,
  occurred_at timestamptz NOT NULL DEFAULT clock_timestamp());
CREATE INDEX recovery_mode_events_scope_idx ON recovery_mode_events (recovery_mode_id, id);

CREATE FUNCTION rf_recovery_mode_guard() RETURNS trigger LANGUAGE plpgsql AS
$$
BEGIN
  IF TG_OP = 'DELETE' THEN
    IF OLD.tenant_id IS NULL OR OLD.state <> 'NORMAL' THEN
      RAISE EXCEPTION 'a recovery_mode row in use cannot be deleted, move it to NORMAL first' USING ERRCODE = '23000';
    END IF;
    RETURN OLD;
  END IF;
  IF TG_OP = 'UPDATE' THEN
    IF NEW.id <> OLD.id OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id THEN
      RAISE EXCEPTION 'recovery_mode scope is fixed' USING ERRCODE = '23514';
    END IF;
    NEW.revision := OLD.revision + 1;
    NEW.updated_at := now();
  END IF;
  IF NEW.state = 'RECONCILE_ONLY' AND (NEW.reason IS NULL OR btrim(NEW.reason) = ''
                                       OR btrim(NEW.entered_by) = '' OR btrim(NEW.backup_id) = '') THEN
    RAISE EXCEPTION 'entering reconcile-only mode records who, why and the backup' USING ERRCODE = '23514';
  END IF;
  IF TG_OP = 'UPDATE' AND OLD.state = 'RECONCILE_ONLY' AND NEW.state = 'NORMAL'
     AND (NEW.left_at IS NULL OR NEW.left_authorized_by IS NULL OR btrim(NEW.left_authorized_by) = ''
          OR NEW.report_sha256 IS NULL) THEN
    RAISE EXCEPTION 'leaving reconcile-only mode records who authorized it, when, and the report hash'
      USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END
$$;
CREATE FUNCTION rf_recovery_mode_audit() RETURNS trigger LANGUAGE plpgsql AS
$$
DECLARE kind text;
BEGIN
  IF TG_OP = 'INSERT' THEN
    kind := CASE WHEN NEW.state = 'NORMAL' THEN 'SEED' ELSE 'ENTER' END;
  ELSIF NEW.state = OLD.state THEN kind := 'REVISE';
  ELSIF NEW.state = 'RECONCILE_ONLY' THEN kind := 'ENTER';
  ELSE kind := 'LEAVE';
  END IF;
  INSERT INTO recovery_mode_events (recovery_mode_id, tenant_id, event, from_state, to_state, actor, backup_id, reason,
                                    report_sha256, revision)
  VALUES (NEW.id, NEW.tenant_id, kind, CASE WHEN TG_OP = 'UPDATE' THEN OLD.state END, NEW.state,
          CASE WHEN NEW.state = 'RECONCILE_ONLY' THEN NEW.entered_by ELSE NEW.left_authorized_by END,
          COALESCE(NEW.backup_id, CASE WHEN TG_OP = 'UPDATE' THEN OLD.backup_id END),
          COALESCE(NEW.reason, CASE WHEN TG_OP = 'UPDATE' THEN OLD.reason END), NEW.report_sha256, NEW.revision);
  RETURN NULL;
END
$$;
-- Append-only, with one exception. Tenant erasure (RET-05, RET-06, DATA-RET-04) keeps the history as mandatory audit
-- and minimises it to safe references: the free-text `reason` of that tenant's events is replaced by the marker
-- '[erased]'. The exception needs the retention gate of 0002 (rf_admin, a RUNNING tenant_erasure job of the same
-- tenant) and changes no other column. The platform history (tenant_id NULL) can never be redacted.
CREATE FUNCTION rf_recovery_events_append_only() RETURNS trigger LANGUAGE plpgsql AS
$$
BEGIN
  IF TG_OP = 'UPDATE' AND OLD.tenant_id IS NOT NULL AND NEW.reason = '[erased]' AND OLD.reason IS DISTINCT FROM NEW.reason
     AND to_jsonb(NEW) - 'reason' = to_jsonb(OLD) - 'reason'
     AND rf_retention_delete_allowed(to_jsonb(OLD))
     AND EXISTS (SELECT 1 FROM retention_jobs j
                 WHERE j.id = NULLIF(current_setting('app.retention_job_id', true), '')::uuid
                   AND j.tenant_id = OLD.tenant_id AND j.state = 'RUNNING' AND j.target_type = 'tenant_erasure') THEN
    RETURN NEW;
  END IF;
  RAISE EXCEPTION 'recovery_mode_events is append-only, % rejected', TG_OP USING ERRCODE = '23000';
END
$$;
CREATE TRIGGER recovery_mode_guard BEFORE INSERT OR UPDATE OR DELETE ON recovery_mode
  FOR EACH ROW EXECUTE FUNCTION rf_recovery_mode_guard();
CREATE TRIGGER recovery_mode_no_truncate BEFORE TRUNCATE ON recovery_mode
  FOR EACH STATEMENT EXECUTE FUNCTION rf_no_truncate();
CREATE TRIGGER recovery_mode_audit AFTER INSERT OR UPDATE ON recovery_mode
  FOR EACH ROW EXECUTE FUNCTION rf_recovery_mode_audit();
CREATE TRIGGER recovery_mode_events_append_only BEFORE UPDATE OR DELETE ON recovery_mode_events
  FOR EACH ROW EXECUTE FUNCTION rf_recovery_events_append_only();
CREATE TRIGGER recovery_mode_events_no_truncate BEFORE TRUNCATE ON recovery_mode_events
  FOR EACH STATEMENT EXECUTE FUNCTION rf_no_truncate();

INSERT INTO recovery_mode (id, tenant_id, state) VALUES (gen_random_uuid(), NULL, 'NORMAL');

REVOKE ALL ON recovery_mode, recovery_mode_events FROM PUBLIC;
REVOKE ALL ON FUNCTION rf_recovery_mode_guard(), rf_recovery_mode_audit(), rf_recovery_events_append_only() FROM PUBLIC;
ALTER TABLE recovery_mode ENABLE ROW LEVEL SECURITY;
ALTER TABLE recovery_mode FORCE ROW LEVEL SECURITY;
CREATE POLICY recovery_scope ON recovery_mode FOR SELECT TO rf_worker, rf_api
  USING (tenant_id IS NULL OR tenant_id = rf_current_tenant());
GRANT SELECT (tenant_id, state, revision) ON recovery_mode TO rf_worker, rf_api;
-- recovery_mode_events carries tenant_id, so DATA-RLS-01 applies: ENABLE and FORCE, and deliberately NO policy. With no
-- policy no non-bypass role sees or writes a row (default deny), on top of the missing grants. The roles that still reach
-- it bypass RLS by attribute, not by policy: rf_admin (the bootstrap superuser, which runs the migrations, the audit
-- trigger rf_recovery_mode_audit and the erasure redaction of rf_recovery_events_append_only) and rf_backup (NOSUPERUSER
-- BYPASSRLS, so pg_dump stays complete). The append-only trigger still binds both.
ALTER TABLE recovery_mode_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE recovery_mode_events FORCE ROW LEVEL SECURITY;
-- rf_admin owns both tables. Ownership is the only write path, and the triggers above bind the owner too.
