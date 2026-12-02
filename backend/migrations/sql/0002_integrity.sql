-- RelayForge production schema, revision 0002: integrity functions and triggers.
-- Source: docs/DATA_MODEL.md DATA-IMM-01, DATA-AUD-01, DATA-T24, T30, T32, T33, T34, T36, T41 and LLD STM-G/STM-X rules.
-- Trigger functions run with the privileges of the caller (no SECURITY DEFINER, DATA-RLS-08).

-- ---------------------------------------------------------------- retention gate (DATA-IMM-01, A2-26)
-- A DELETE on an immutable table is allowed only for rf_admin while the transaction-local setting
-- app.retention_job_id names a RUNNING retention_jobs row of the same tenant. No DDL, no DISABLE TRIGGER.
CREATE FUNCTION rf_retention_delete_allowed(row_data jsonb) RETURNS boolean LANGUAGE sql STABLE AS
$$
  SELECT current_user = 'rf_admin' AND EXISTS (
    SELECT 1 FROM retention_jobs j
    WHERE j.state = 'RUNNING'
      AND j.id = NULLIF(current_setting('app.retention_job_id', true), '')::uuid
      AND (row_data ->> 'tenant_id' IS NULL OR j.tenant_id = (row_data ->> 'tenant_id')::uuid))
$$;

-- Full immutability: any UPDATE is rejected, DELETE only through the retention gate.
CREATE FUNCTION rf_immutable() RETURNS trigger LANGUAGE plpgsql AS
$$
BEGIN
  IF TG_OP = 'DELETE' THEN
    IF rf_retention_delete_allowed(to_jsonb(OLD)) THEN RETURN OLD; END IF;
  END IF;
  RAISE EXCEPTION '% is immutable, % rejected', TG_TABLE_NAME, TG_OP USING ERRCODE = '23000';
END
$$;

CREATE FUNCTION rf_no_truncate() RETURNS trigger LANGUAGE plpgsql AS
$$
BEGIN
  RAISE EXCEPTION '% cannot be truncated', TG_TABLE_NAME USING ERRCODE = '23000';
END
$$;

-- Column-restricted immutability. TG_ARGV[0] = comma separated list of columns that may change.
-- TG_ARGV[1], TG_ARGV[2] (optional) = column and value: the row may change only while OLD.<column> = <value>.
CREATE FUNCTION rf_restrict_update() RETURNS trigger LANGUAGE plpgsql AS
$$
DECLARE
  allowed text[] := string_to_array(TG_ARGV[0], ',');
  gate_col text := NULLIF(TG_ARGV[1], '');
  gate_val text := NULLIF(TG_ARGV[2], '');
BEGIN
  IF TG_OP = 'DELETE' THEN
    IF rf_retention_delete_allowed(to_jsonb(OLD)) THEN RETURN OLD; END IF;
    RAISE EXCEPTION '% rows cannot be deleted', TG_TABLE_NAME USING ERRCODE = '23000';
  END IF;
  IF (to_jsonb(OLD) - allowed) IS DISTINCT FROM (to_jsonb(NEW) - allowed) THEN
    RAISE EXCEPTION 'only columns (%) may change on %', TG_ARGV[0], TG_TABLE_NAME USING ERRCODE = '23000';
  END IF;
  IF gate_col IS NOT NULL AND to_jsonb(NEW) <> to_jsonb(OLD)
     AND (to_jsonb(OLD) ->> gate_col) IS DISTINCT FROM gate_val THEN
    RAISE EXCEPTION '% row is final once % leaves %', TG_TABLE_NAME, gate_col, gate_val USING ERRCODE = '23000';
  END IF;
  RETURN NEW;
END
$$;

-- ---------------------------------------------------------------- immutable tables (DATA-IMM-01, DATA-AUD-01)
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['capabilities','plan_revisions','prompt_versions','model_profiles','policy_versions',
      'privacy_versions','eval_datasets','eval_cases','artifact_blobs','run_events','tenant_events','transition_keys',
      'audit_events','security_audit_events','approval_decisions'] LOOP
    EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON %I FOR EACH ROW EXECUTE FUNCTION rf_immutable()',
                   t || '_immutable', t);
    EXECUTE format('CREATE TRIGGER %I BEFORE TRUNCATE ON %I FOR EACH STATEMENT EXECUTE FUNCTION rf_no_truncate()',
                   t || '_no_truncate', t);
  END LOOP;
END
$$;

-- ---------------------------------------------------------------- column-restricted tables (DATA-IMM-01)
CREATE TRIGGER connector_revisions_restrict BEFORE UPDATE OR DELETE ON connector_revisions
  FOR EACH ROW EXECUTE FUNCTION rf_restrict_update('lifecycle_state,validated_at,revoked_by,revoked_at,revoke_reason,updated_at');
CREATE TRIGGER validation_reports_restrict BEFORE UPDATE OR DELETE ON validation_reports
  FOR EACH ROW EXECUTE FUNCTION rf_restrict_update('outcome,checks,not_tested,finished_at,artifact_id', 'outcome', 'PENDING');
CREATE TRIGGER entity_revisions_restrict BEFORE UPDATE OR DELETE ON entity_revisions
  FOR EACH ROW EXECUTE FUNCTION rf_restrict_update('lifecycle,legal_hold');
CREATE TRIGGER activations_restrict BEFORE UPDATE OR DELETE ON activations
  FOR EACH ROW EXECUTE FUNCTION rf_restrict_update('status,stale_reason,revoked_by,revoked_at,revoke_reason,updated_at,revision');
CREATE TRIGGER artifacts_restrict BEFORE UPDATE OR DELETE ON artifacts
  FOR EACH ROW EXECUTE FUNCTION rf_restrict_update('state,deleted_at,expires_at,legal_hold');
CREATE TRIGGER receipts_restrict BEFORE UPDATE OR DELETE ON receipts
  FOR EACH ROW EXECUTE FUNCTION rf_restrict_update(
    'verification_state,verification_capability_id,verification_evidence,verified_at,attested_by,attestation_reason',
    'verification_state', 'PENDING');
CREATE TRIGGER action_intents_restrict BEFORE UPDATE OR DELETE ON action_intents
  FOR EACH ROW EXECUTE FUNCTION rf_restrict_update(
    'dispatch_state,approval_id,reservation_id,claim_generation,claim_epoch,claim_deadline_at,claimed_by,claimed_at,updated_at,revision');
CREATE TRIGGER context_envelopes_restrict BEFORE UPDATE OR DELETE ON context_envelopes
  FOR EACH ROW EXECUTE FUNCTION rf_restrict_update('input_tokens,input_tokens_state,invalidated_at,invalidation_reason');

-- contract_revisions: everything while DRAFT, nothing after PUBLISHED.
CREATE FUNCTION rf_contract_revision_guard() RETURNS trigger LANGUAGE plpgsql AS
$$
BEGIN
  IF TG_OP = 'DELETE' THEN
    IF rf_retention_delete_allowed(to_jsonb(OLD)) THEN RETURN OLD; END IF;
    RAISE EXCEPTION 'contract_revisions rows cannot be deleted' USING ERRCODE = '23000';
  END IF;
  IF OLD.state = 'PUBLISHED' THEN
    RAISE EXCEPTION 'a published contract revision is immutable' USING ERRCODE = '23000';
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER contract_revisions_guard BEFORE UPDATE OR DELETE ON contract_revisions
  FOR EACH ROW EXECUTE FUNCTION rf_contract_revision_guard();

-- ---------------------------------------------------------------- commands and reconciliations (STM-X-13)
-- A request may only move forward. rf_relay may only move PERSISTED to DELIVERED, so a compromised
-- relay cannot mark a command APPLIED or REJECTED. Column grants additionally limit rf_relay to state and delivered_at.
CREATE FUNCTION rf_request_state_guard() RETURNS trigger LANGUAGE plpgsql AS
$$
DECLARE
  ranks text[] := ARRAY['PERSISTED','DELIVERED','APPLIED','REJECTED'];
BEGIN
  IF OLD.state IN ('APPLIED','REJECTED') AND NEW.state <> OLD.state THEN
    RAISE EXCEPTION '% already resolved', TG_TABLE_NAME USING ERRCODE = '23514';
  END IF;
  IF array_position(ranks, NEW.state) < array_position(ranks, OLD.state) THEN
    RAISE EXCEPTION '% state cannot move backwards', TG_TABLE_NAME USING ERRCODE = '23514';
  END IF;
  IF current_user = 'rf_relay' AND NOT (OLD.state = 'PERSISTED' AND NEW.state = 'DELIVERED') THEN
    RAISE EXCEPTION 'rf_relay may only move PERSISTED to DELIVERED' USING ERRCODE = '42501';
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER commands_state_guard BEFORE UPDATE ON commands
  FOR EACH ROW EXECUTE FUNCTION rf_request_state_guard();
CREATE TRIGGER reconciliations_state_guard BEFORE UPDATE ON reconciliations
  FOR EACH ROW EXECUTE FUNCTION rf_request_state_guard();

-- ---------------------------------------------------------------- runs (STM-X-01, STM-G-04, STM-X-04)
CREATE FUNCTION rf_run_terminal_guard() RETURNS trigger LANGUAGE plpgsql AS
$$
BEGIN
  IF OLD.status IN ('COMPLETED','FAILED','DENIED','CANCELLED','EXPIRED') AND NEW.status <> OLD.status THEN
    RAISE EXCEPTION 'a terminal run status cannot change' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER runs_terminal_guard BEFORE UPDATE ON runs
  FOR EACH ROW EXECUTE FUNCTION rf_run_terminal_guard();

CREATE FUNCTION rf_run_terminal_effects() RETURNS trigger LANGUAGE plpgsql AS
$$
BEGIN
  IF EXISTS (
       SELECT 1 FROM action_proposals p
       WHERE p.tenant_id = NEW.tenant_id AND p.run_id = NEW.id
         AND (p.status IN ('DISPATCHING','OUTCOME_UNKNOWN')
              OR (p.status = 'INTENT_RECORDED' AND EXISTS (
                    SELECT 1 FROM action_intents i
                    WHERE i.tenant_id = p.tenant_id AND i.action_id = p.id AND i.dispatch_state = 'CLAIMED'))))
     OR EXISTS (
       SELECT 1 FROM resource_reservations r
       WHERE r.tenant_id = NEW.tenant_id AND r.holder_run_id = NEW.id AND r.state = 'QUARANTINED') THEN
    RAISE EXCEPTION 'run % cannot be terminal while an effect is unresolved or a reservation is quarantined', NEW.id
      USING ERRCODE = '23514';
  END IF;
  RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER runs_terminal_effects AFTER INSERT OR UPDATE ON runs
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
  WHEN (NEW.status IN ('COMPLETED','FAILED','DENIED','CANCELLED','EXPIRED'))
  EXECUTE FUNCTION rf_run_terminal_effects();

-- ---------------------------------------------------------------- actions (STM-G-06, DATA-T34, DATA-T36)
CREATE FUNCTION rf_action_mode_guard() RETURNS trigger LANGUAGE plpgsql AS
$$
BEGIN
  IF (SELECT r.mode FROM runs r WHERE r.tenant_id = NEW.tenant_id AND r.id = NEW.run_id) IS DISTINCT FROM 'live' THEN
    RAISE EXCEPTION 'a shadow or dry_run run cannot hold a WRITE action past intent' USING ERRCODE = '23514';
  END IF;
  RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER action_proposals_mode_guard AFTER INSERT OR UPDATE ON action_proposals
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
  WHEN (NEW.effect_class = 'WRITE'
        AND NEW.status IN ('INTENT_RECORDED','DISPATCHING','OUTCOME_UNKNOWN','VERIFIED_SUCCESS'))
  EXECUTE FUNCTION rf_action_mode_guard();

CREATE FUNCTION rf_intent_hash_guard() RETURNS trigger LANGUAGE plpgsql AS
$$
DECLARE p record;
BEGIN
  SELECT canonical_hash, hash_version INTO p FROM action_proposals
    WHERE tenant_id = NEW.tenant_id AND id = NEW.action_id;
  IF NOT FOUND OR p.canonical_hash <> NEW.canonical_hash OR p.hash_version <> NEW.hash_version THEN
    RAISE EXCEPTION 'intent hash differs from the proposal hash' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER action_intents_hash_guard BEFORE INSERT OR UPDATE ON action_intents
  FOR EACH ROW EXECUTE FUNCTION rf_intent_hash_guard();

CREATE FUNCTION rf_receipt_verifier_guard() RETURNS trigger LANGUAGE plpgsql AS
$$
BEGIN
  IF NEW.verification_capability_id IS NOT NULL AND NEW.verification_capability_id = (
       SELECT capability_id FROM action_proposals WHERE tenant_id = NEW.tenant_id AND id = NEW.action_id) THEN
    RAISE EXCEPTION 'a write connector cannot verify itself' USING ERRCODE = '23514';
  END IF;
  IF NEW.attested_by IS NOT NULL AND NEW.verification_capability_id IS NOT NULL THEN
    RAISE EXCEPTION 'a manual attestation carries no verification capability' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER receipts_verifier_guard BEFORE INSERT OR UPDATE ON receipts
  FOR EACH ROW EXECUTE FUNCTION rf_receipt_verifier_guard();

-- ---------------------------------------------------------------- reconciliations (A2-18)
CREATE FUNCTION rf_reconciliation_attestation_guard() RETURNS trigger LANGUAGE plpgsql AS
$$
BEGIN
  IF NEW.requested_by = (SELECT r.requested_by FROM runs r WHERE r.tenant_id = NEW.tenant_id AND r.id = NEW.run_id)
     OR EXISTS (SELECT 1 FROM approvals a
                WHERE a.tenant_id = NEW.tenant_id AND a.action_id = NEW.action_id
                  AND a.maker_principal_id = NEW.requested_by) THEN
    RAISE EXCEPTION 'SELF_ATTESTATION_FORBIDDEN' USING ERRCODE = '23514';
  END IF;
  RETURN NULL;
END
$$;
CREATE CONSTRAINT TRIGGER reconciliations_attestation_guard AFTER INSERT OR UPDATE OF requested_by, resolution
  ON reconciliations DEFERRABLE INITIALLY IMMEDIATE FOR EACH ROW
  WHEN (NEW.resolution IN ('CONFIRM_SUCCESS','CONFIRM_NO_EFFECT','MARK_FAILED'))
  EXECUTE FUNCTION rf_reconciliation_attestation_guard();

-- ---------------------------------------------------------------- artifacts (DATA-T41)
CREATE FUNCTION rf_blob_size_guard() RETURNS trigger LANGUAGE plpgsql AS
$$
BEGIN
  IF octet_length(NEW.content) IS DISTINCT FROM (
       SELECT byte_size FROM artifacts WHERE tenant_id = NEW.tenant_id AND id = NEW.artifact_id) THEN
    RAISE EXCEPTION 'blob size differs from artifacts.byte_size' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER artifact_blobs_size_guard BEFORE INSERT ON artifact_blobs
  FOR EACH ROW EXECUTE FUNCTION rf_blob_size_guard();
