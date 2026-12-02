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
