"""Append-only audit and immutability triggers (DATA-AUD-01, DATA-RLS-06, DATA-IMM-01, A2-26) on the production schema."""
import uuid
from datetime import UTC, datetime

import psycopg
import pytest
from dbseed import h, ins, u
from dbutil import execute, q
from expectations import SERVICE_ROLES
from psycopg import conninfo, errors

IMMUTABLE = ["capabilities", "plan_revisions", "prompt_versions", "model_profiles", "policy_versions", "privacy_versions",
             "eval_datasets", "eval_cases", "artifact_blobs", "run_events", "tenant_events", "transition_keys", "audit_events",
             "security_audit_events", "approval_decisions"]


def _adm(env):
    return psycopg.connect(env.dsn["rf_admin"])


# ---------------------------------------------------------------- audit_events
def test_service_roles_can_append_and_read_their_own_audit_rows_only(env):
    for role in ("rf_api", "rf_worker"):
        rid = uuid.uuid4()
        q(env.dsn[role], "INSERT INTO audit_events (tenant_id, id, event_type, actor_kind) VALUES (%s, %s, 'test.append', 'SERVICE')",
          tenant=env.A.tenant, params=(env.A.tenant, rid))
        rows = q(env.dsn[role], "SELECT DISTINCT tenant_id FROM audit_events", tenant=env.A.tenant)
        assert {r[0] for r in rows} == {env.A.tenant}
        with pytest.raises(errors.InsufficientPrivilege):
            q(env.dsn[role], "INSERT INTO audit_events (tenant_id, id, event_type, actor_kind) VALUES (%s, %s, 'x', 'SERVICE')",
              tenant=env.A.tenant, params=(env.B.tenant, uuid.uuid4()))
    for role in ("rf_relay", "rf_grader"):
        with pytest.raises(errors.InsufficientPrivilege):
            q(env.dsn[role], "SELECT count(*) FROM audit_events", tenant=env.A.tenant)


@pytest.mark.parametrize("role", SERVICE_ROLES)
def test_service_roles_cannot_update_delete_or_truncate_audit_events(env, role):
    for stmt in ("UPDATE audit_events SET reason_code = 'X'", "DELETE FROM audit_events", "TRUNCATE audit_events"):
        with pytest.raises(errors.InsufficientPrivilege):
            q(env.dsn[role], stmt, tenant=env.A.tenant)


def test_a_mistaken_grant_still_cannot_change_audit_rows_because_no_policy_allows_it(env):
    """DATA-RLS-06: separate INSERT and SELECT policies and no UPDATE or DELETE policy."""
    before = q(env.dsn["rf_admin"], "SELECT count(*) FROM audit_events")[0][0]
    with psycopg.connect(conninfo.make_conninfo(env.super_dsn, dbname=env.db)) as c:  # superuser, only to simulate the mistake
        c.execute("GRANT UPDATE, DELETE ON audit_events TO rf_api, rf_worker")
        for role in ("rf_api", "rf_worker"):
            c.execute(f"SET LOCAL ROLE {role}")
            c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(env.A.tenant),))
            assert c.execute("UPDATE audit_events SET reason_code = 'TAMPERED'").rowcount == 0
            assert c.execute("DELETE FROM audit_events").rowcount == 0
            c.execute("RESET ROLE")
        c.rollback()  # the grant itself is rolled back too
    assert q(env.dsn["rf_admin"], "SELECT count(*) FROM audit_events")[0][0] == before
    assert q(env.dsn["rf_admin"], "SELECT count(*) FROM audit_events WHERE reason_code = 'TAMPERED'")[0][0] == 0


def test_even_the_owner_cannot_update_delete_or_truncate_audit_events(env):
    """Second barrier. The documentation does not claim tamper-proof storage against superusers (H§9)."""
    for stmt in ("UPDATE audit_events SET reason_code = 'X'", "DELETE FROM audit_events", "TRUNCATE audit_events"):
        with _adm(env) as c:
            with pytest.raises(errors.IntegrityError):
                c.execute(stmt)


def test_security_audit_events_are_insert_only_for_service_roles_and_readable_by_admin(env):
    for role in ("rf_api", "rf_worker"):
        q(env.dsn[role], "INSERT INTO security_audit_events (id, event_type, requested_workspace) VALUES (%s, 'WORKSPACE_NOT_PERMITTED', 'x')",
          params=(uuid.uuid4(),))
        with pytest.raises(errors.InsufficientPrivilege):
            q(env.dsn[role], "SELECT count(*) FROM security_audit_events")
        with pytest.raises(errors.InsufficientPrivilege):
            q(env.dsn[role], "UPDATE security_audit_events SET reason_code = 'X'")
    assert q(env.dsn["rf_admin"], "SELECT count(*) FROM security_audit_events")[0][0] >= 3
    with _adm(env) as c:
        with pytest.raises(errors.IntegrityError):
            c.execute("UPDATE security_audit_events SET reason_code = 'X'")


# ---------------------------------------------------------------- immutable tables
@pytest.mark.parametrize("table", IMMUTABLE)
def test_immutable_tables_reject_update_delete_and_truncate_even_for_the_owner(env, table):
    column = {"run_events": "type", "tenant_events": "type", "security_audit_events": "event_type"}.get(table, "created_at")
    if table == "artifact_blobs":
        column = "content"
    for stmt in (f"UPDATE {table} SET {column} = {column}", f"DELETE FROM {table}"):
        with _adm(env) as c:
            with pytest.raises(errors.IntegrityError):
                c.execute(stmt)
    # TRUNCATE is refused either by the BEFORE TRUNCATE trigger or, for a table that other tables reference, by PostgreSQL itself
    with _adm(env) as c:
        with pytest.raises((errors.IntegrityError, errors.FeatureNotSupported)):
            c.execute(f"TRUNCATE {table}")
    trig = q(env.dsn["rf_admin"], "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                                  "WHERE c.relname = %s AND NOT t.tgisinternal AND (t.tgtype & 32) = 32", params=(table,))
    assert trig == [(1,)]


def _running_job(c, tenant, state="RUNNING"):
    job = u()
    ins(c, "retention_jobs", tenant_id=tenant, id=job, retention_class="ret:operational", target_type="run_events", criteria={},
        state=state)
    return job


def test_retention_delete_needs_a_running_job_of_the_same_tenant_and_rf_admin(env, fresh):
    with _adm(env) as c:
        run = fresh.run
        for seq in (10, 11, 12, 13):
            ins(c, "run_events", tenant_id=fresh.tenant, run_id=run, sequence=seq, event_id=u(), type="t", control_revision=1)
        running = _running_job(c, fresh.tenant)
        scheduled = _running_job(c, fresh.tenant, "SCHEDULED")
        other = _running_job(c, env.A.tenant)
        c.commit()
        delete = "DELETE FROM run_events WHERE tenant_id = %s AND run_id = %s AND sequence = %s"
        for job in (None, str(scheduled), str(other), str(uuid.uuid4()), ""):
            with pytest.raises(errors.IntegrityError):
                with c.transaction():
                    if job is not None:
                        c.execute("SELECT set_config('app.retention_job_id', %s, true)", (job,))
                    c.execute(delete, (fresh.tenant, run, 10))
        with c.transaction():
            c.execute("SELECT set_config('app.retention_job_id', %s, true)", (str(running),))
            assert c.execute(delete, (fresh.tenant, run, 10)).rowcount == 1
            # the gate never opens UPDATE
            with pytest.raises(errors.IntegrityError):
                c.execute("UPDATE run_events SET type = 'x' WHERE tenant_id = %s AND sequence = 11", (fresh.tenant,))


def test_a_service_role_cannot_use_the_retention_gate(env, fresh):
    with _adm(env) as c:
        job = _running_job(c, fresh.tenant)
        c.commit()
    with psycopg.connect(env.dsn["rf_worker"]) as c, c.transaction():
        c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(fresh.tenant),))
        c.execute("SELECT set_config('app.retention_job_id', %s, true)", (str(job),))
        with pytest.raises(errors.InsufficientPrivilege):
            c.execute("DELETE FROM run_events")


def test_purge_does_not_need_ddl_and_does_not_block_concurrent_audit_inserts(env, fresh):
    with _adm(env) as purge:
        job = _running_job(purge, fresh.tenant)
        purge.commit()
        purge.execute("SELECT set_config('app.retention_job_id', %s, true)", (str(job),))
        purge.execute("DELETE FROM run_events WHERE tenant_id = %s", (fresh.tenant,))  # transaction left open
        # no ACCESS EXCLUSIVE lock is taken: a concurrent audit insert completes while the purge Tx is open
        with psycopg.connect(env.dsn["rf_api"], options="-c lock_timeout=2000") as other, other.transaction():
            other.execute("SELECT set_config('app.tenant_id', %s, true)", (str(fresh.tenant),))
            other.execute("INSERT INTO audit_events (tenant_id, id, event_type, actor_kind) VALUES (%s, %s, 'during.purge', 'SYSTEM')",
                          (fresh.tenant, uuid.uuid4()))
        purge.rollback()


# ---------------------------------------------------------------- column-restricted tables (DATA-IMM-01)
def _try(env, stmt, params=()):
    with _adm(env) as c:
        c.execute(stmt, params)
        c.commit()


def _must_fail(env, stmt, params=()):
    with _adm(env) as c:
        with pytest.raises(errors.IntegrityError):
            c.execute(stmt, params)


def test_connector_revision_columns(env, fresh):
    _try(env, "UPDATE connector_revisions SET lifecycle_state = 'VALIDATING', updated_at = now() WHERE id = %s", (fresh.connector_rev,))
    _try(env, "UPDATE connector_revisions SET lifecycle_state = 'REVOKED', revoked_by = %s, revoked_at = now(), revoke_reason = 'x' "
              "WHERE id = %s", (fresh.checker, fresh.connector_rev))
    for stmt in ("UPDATE connector_revisions SET manifest = '{\"a\":1}' WHERE id = %s",
                 "UPDATE connector_revisions SET read_secret_ref = '{}' WHERE id = %s",
                 "UPDATE connector_revisions SET network_scopes = '[\"x\"]' WHERE id = %s",
                 "UPDATE connector_revisions SET adapter_fingerprint = 'other' WHERE id = %s",
                 "DELETE FROM connector_revisions WHERE id = %s"):
        _must_fail(env, stmt, (fresh.connector_rev,))


def test_validation_report_completes_once_from_pending(env, fresh):
    report = q(env.dsn["rf_admin"], "SELECT id FROM validation_reports WHERE tenant_id = %s", params=(fresh.tenant,))[0][0]
    _must_fail(env, "UPDATE validation_reports SET config_hash = %s WHERE id = %s", (h(), report))
    _try(env, "UPDATE validation_reports SET outcome = 'PASSED', checks = '[1]', finished_at = now() WHERE id = %s", (report,))
    _must_fail(env, "UPDATE validation_reports SET outcome = 'FAILED' WHERE id = %s", (report,))  # final once it leaves PENDING
    _must_fail(env, "UPDATE validation_reports SET checks = '[2]' WHERE id = %s", (report,))


def test_artifact_content_metadata_is_frozen_but_lifecycle_columns_change(env, fresh):
    _try(env, "UPDATE artifacts SET legal_hold = true, expires_at = now() + interval '1 day' WHERE id = %s", (fresh.artifact,))
    _try(env, "UPDATE artifacts SET state = 'DELETED', deleted_at = now() WHERE id = %s", (fresh.artifact,))
    for stmt in ("UPDATE artifacts SET byte_size = byte_size + 1 WHERE id = %s", "UPDATE artifacts SET checksum_sha256 = '\\x00'::bytea WHERE id = %s",
                 "UPDATE artifacts SET sensitivity = 'PUBLIC' WHERE id = %s", "UPDATE artifacts SET storage_ref = 'x' WHERE id = %s",
                 "DELETE FROM artifacts WHERE id = %s"):
        _must_fail(env, stmt, (fresh.artifact,))


def test_receipt_verification_is_written_once_from_pending(env, fresh):
    _must_fail(env, "UPDATE receipts SET external_reference = 'x' WHERE id = %s", (fresh.receipt,))
    _must_fail(env, "UPDATE receipts SET response_digest = %s WHERE id = %s", (h(), fresh.receipt))
    _try(env, "UPDATE receipts SET verification_state = 'VERIFIED_SUCCESS', verification_capability_id = %s, verified_at = now(), "
              "verification_evidence = '{}' WHERE id = %s", (fresh.read_cap, fresh.receipt))
    _must_fail(env, "UPDATE receipts SET verification_state = 'DISCREPANCY' WHERE id = %s", (fresh.receipt,))
    _must_fail(env, "UPDATE receipts SET verification_evidence = '{\"x\":1}' WHERE id = %s", (fresh.receipt,))


def test_activation_status_changes_but_the_manifest_does_not(env, fresh):
    _try(env, "UPDATE activations SET status = 'STALE', stale_reason = 'DEPENDENCY_CHANGED', updated_at = now(), revision = revision + 1 "
              "WHERE id = %s", (fresh.activation,))
    _try(env, "UPDATE activations SET status = 'REVOKED', revoked_by = %s, revoked_at = now(), revoke_reason = 'x' WHERE id = %s",
         (fresh.checker, fresh.activation))
    for stmt in ("UPDATE activations SET manifest = '{\"a\":1}' WHERE id = %s", "UPDATE activations SET manifest_hash = '\\x00'::bytea WHERE id = %s",
                 "UPDATE activations SET scope = '{\"a\":1}' WHERE id = %s", "UPDATE activations SET expires_at = now() WHERE id = %s",
                 "UPDATE activations SET revocation_epoch = revocation_epoch + 1 WHERE id = %s"):
        _must_fail(env, stmt, (fresh.activation,))


def test_action_intent_claim_columns_change_but_the_bound_content_does_not(env, fresh):
    intent = q(env.dsn["rf_admin"], "SELECT id FROM action_intents WHERE tenant_id = %s", params=(fresh.tenant,))[0][0]
    _try(env, "UPDATE action_intents SET dispatch_state = 'CLAIMED', claim_generation = 1, claim_epoch = 1, "
              "claim_deadline_at = now() + interval '1 min', claimed_by = 'w1', claimed_at = now(), updated_at = now() WHERE id = %s",
         (intent,))
    for stmt in ("UPDATE action_intents SET idempotency_key = 'other' WHERE id = %s",
                 "UPDATE action_intents SET canonical_hash = '\\x00'::bytea WHERE id = %s",
                 "UPDATE action_intents SET audit_event_id = gen_random_uuid() WHERE id = %s",
                 "UPDATE action_intents SET action_id = gen_random_uuid() WHERE id = %s",
                 "UPDATE action_intents SET expected_resource_state = '{}' WHERE id = %s"):
        _must_fail(env, stmt, (intent,))


def test_context_envelope_token_columns_change_but_the_composition_does_not(env, fresh):
    _try(env, "UPDATE context_envelopes SET input_tokens = 12, input_tokens_state = 'ACTUAL', invalidated_at = now(), "
              "invalidation_reason = 'STALE' WHERE id = %s", (fresh.envelope,))
    for stmt in ("UPDATE context_envelopes SET composition = '{\"x\":1}' WHERE id = %s",
                 "UPDATE context_envelopes SET envelope_hash = '\\x00'::bytea WHERE id = %s",
                 "UPDATE context_envelopes SET token_budget = 1 WHERE id = %s"):
        _must_fail(env, stmt, (fresh.envelope,))


def test_entity_revision_lifecycle_changes_but_history_does_not(env, fresh):
    _try(env, "UPDATE entity_revisions SET lifecycle = 'EXPIRED', legal_hold = true WHERE entity_id = %s", (fresh.entity,))
    for stmt in ("UPDATE entity_revisions SET value = '{}' WHERE entity_id = %s", "UPDATE entity_revisions SET provenance = '{\"forged\": true}' WHERE entity_id = %s",
                 "DELETE FROM entity_revisions WHERE entity_id = %s"):
        _must_fail(env, stmt, (fresh.entity,))


def test_immutability_is_defined_by_triggers_that_exist_in_the_catalog(env):
    rows = q(env.dsn["rf_admin"], "SELECT c.relname, t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                                  "WHERE NOT t.tgisinternal AND t.tgname LIKE '%%\\_immutable' ESCAPE '\\'")
    assert {r[0] for r in rows} == set(IMMUTABLE)
    for table in ("connector_revisions", "validation_reports", "contract_revisions", "entity_revisions", "activations",
                  "artifacts", "receipts", "action_intents", "context_envelopes"):
        names = {r[0] for r in q(env.dsn["rf_admin"], "SELECT t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                                                      "WHERE NOT t.tgisinternal AND c.relname = %s", params=(table,))}
        assert any(n.endswith(("_restrict", "_guard")) for n in names), table
    _ = (datetime.now(UTC), execute)
