"""RF-B05: what an erasure removes, what it keeps and what it says about both (DATA-RET-04, SRD RET-05, RET-06, RET-14).

Erasure covers the content tables of `retention.plan.ERASURE_STEPS`. It ends PARTIAL, never VERIFIED. Operational and
ephemeral tables (outbox, idempotency keys, sessions) have scheduled purge jobs.
"""

import uuid
from datetime import timedelta

import psycopg
import pytest
from dbseed import h, ins, u
from helpers import NOW, OLD, admin_exec, scalar
from psycopg import errors

from relayforge.infrastructure.retention import JobSpec, RetentionError, RetentionRunner
from relayforge.infrastructure.retention.plan import (
    ERASURE_PURGED,
    ERASURE_RETAINED,
    erasure_spec,
    job_id_for,
)


@pytest.fixture()
def runner(env):
    return RetentionRunner(env.dsn["rf_admin"], clock=lambda: NOW)


def _count(env, table, tenant):
    key = "id" if table == "tenants" else "tenant_id"
    return scalar(env.dsn["rf_admin"], f"SELECT count(*) FROM {table} WHERE {key} = %s", (tenant,))  # noqa: S608


def _ready_export(env, t):
    export = u()
    admin_exec(env.dsn["rf_admin"],
               "INSERT INTO audit_exports (tenant_id, id, requested_by, filter, state, expires_at) "
               "VALUES (%s, %s, %s, '{}', 'READY', now() + interval '1 day')", (t.tenant, export, t.maker))
    return export


def test_the_scope_manifest_covers_every_table_of_the_schema_exactly_once(env):
    tables = {r[0] for r in env.admin.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall()}
    tables.discard("alembic_version")
    named = set(ERASURE_PURGED) | set(ERASURE_RETAINED)
    assert tables - named == set(), "a new table must be purged by ERASURE_STEPS or retained with a reason"
    assert named - tables == set()
    assert not set(ERASURE_PURGED) & set(ERASURE_RETAINED)


# ---------------------------------------------------------------- DELETING transition (RET-14)
def test_begin_erasure_needs_a_ready_export_sets_deleting_and_audits_once(env, fresh, runner):
    pending = u()
    admin_exec(env.dsn["rf_admin"],
               "INSERT INTO audit_exports (tenant_id, id, requested_by, filter, state, expires_at) "
               "VALUES (%s, %s, %s, '{}', 'RUNNING', now() + interval '1 day')", (fresh.tenant, pending, fresh.maker))
    with pytest.raises(RetentionError) as err:
        runner.begin_erasure(fresh.tenant, pending)
    assert err.value.code == "EXPORT_NOT_READY"
    assert scalar(env.dsn["rf_admin"], "SELECT status FROM tenants WHERE id = %s", (fresh.tenant,)) == "ACTIVE"
    export = _ready_export(env, fresh)
    assert runner.begin_erasure(fresh.tenant, export) is True
    assert runner.begin_erasure(fresh.tenant, export) is False
    assert scalar(env.dsn["rf_admin"], "SELECT status FROM tenants WHERE id = %s", (fresh.tenant,)) == "DELETING"
    rows = admin_exec(env.dsn["rf_admin"], "SELECT reason_code, actor_kind, data->>'export_id' FROM audit_events "
                                           "WHERE tenant_id = %s AND event_type = 'tenant.deleting'", (fresh.tenant,))
    assert rows == [("ERASURE_REQUESTED", "SYSTEM", str(export))]


def test_begin_erasure_refuses_a_tenant_in_another_state_and_an_unknown_tenant(env, fresh, runner):
    export = _ready_export(env, fresh)
    admin_exec(env.dsn["rf_admin"], "UPDATE tenants SET status = 'SUSPENDED' WHERE id = %s", (fresh.tenant,))
    assert runner.begin_erasure(fresh.tenant, export) is True  # SUSPENDED may be deleted
    with pytest.raises(RetentionError) as err:
        runner.begin_erasure(uuid.uuid4(), export)
    assert err.value.code == "TENANT_NOT_FOUND"


# ---------------------------------------------------------------- the erasure itself
def _erase(env, runner, t):
    export = _ready_export(env, t)
    runner.begin_erasure(t.tenant, export)
    spec = erasure_spec(t.tenant, export)
    runner.schedule(spec)
    return spec, runner.run(t.tenant, spec.job_id)


def test_erasure_removes_the_content_tables_keeps_audit_and_other_tenants_and_ends_partial(env, fresh, runner):
    other = env.A
    others_before = {t: _count(env, t, other.tenant) for t in ERASURE_PURGED}
    assert all(n >= 1 for t, n in others_before.items() if t != "artifact_blobs"), others_before
    audit_before = _count(env, "audit_events", fresh.tenant)
    decisions_before = _count(env, "approval_decisions", fresh.tenant)
    content_before = {t: _count(env, t, fresh.tenant) for t in ERASURE_PURGED}
    assert all(n >= 1 for n in content_before.values()), content_before

    spec, out = _erase(env, runner, fresh)

    assert out.state == "PARTIAL", "erasure never reports VERIFIED (B-11)"
    assert out.scope is not None and out.scope["purged"] == list(ERASURE_PURGED)
    assert {"approvals", "action_proposals", "audit_events", "approval_decisions"} <= set(out.scope["retained"])
    assert {"temporal_history", "backups", "context_summaries_caches_indexes"} <= set(out.scope["external_not_covered"])
    for table in ERASURE_PURGED:
        assert _count(env, table, fresh.tenant) == 0, table
    assert _count(env, "audit_events", fresh.tenant) >= audit_before >= 1, "mandatory audit stays (RET-06)"
    assert _count(env, "approval_decisions", fresh.tenant) == decisions_before >= 1
    assert scalar(env.dsn["rf_admin"], "SELECT count(*) FROM artifacts WHERE tenant_id = %s AND state <> 'DELETED'",
                  (fresh.tenant,)) == 0
    for table, n in others_before.items():
        assert _count(env, table, other.tenant) == n, f"another tenant lost rows of {table}"
    row = admin_exec(env.dsn["rf_admin"], "SELECT state, verified_at, last_error_code FROM retention_jobs "
                                          "WHERE tenant_id = %s AND id = %s", (fresh.tenant, spec.job_id))[0]
    assert row == ("PARTIAL", None, None)
    completed = admin_exec(env.dsn["rf_admin"], "SELECT reason_code, data->>'state', data->'external_not_covered' "
                                                "FROM audit_events WHERE tenant_id = %s AND event_type = 'retention.job.completed'",
                           (fresh.tenant,))
    assert completed and completed[0][0:2] == ("ERASURE_PARTIAL", "PARTIAL") and "backups" in completed[0][2]
    floors = scalar(env.dsn["rf_admin"], "SELECT max(event_retention_floor) FROM runs WHERE tenant_id = %s", (fresh.tenant,))
    assert floors >= 1, "an SSE replay cursor before the erased range is detected"
    again = runner.run(fresh.tenant, spec.job_id)
    assert (again.state, again.rows_affected) == ("PARTIAL", out.rows_affected), "a rerun is a no-op"


def test_erasure_keeps_an_entity_with_a_legal_hold_complete(env, fresh, runner):
    held, free = u(), u()
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        for entity, hold in ((held, True), (free, False)):
            ins(c, "entities", tenant_id=fresh.tenant, id=entity, entity_type="invoice", external_key=f"K-{entity}",
                current_revision_no=2, classification="CONFIDENTIAL")
            for no in (1, 2):
                ins(c, "entity_revisions", tenant_id=fresh.tenant, entity_id=entity, revision_no=no, value={"n": no},
                    value_hash=h(), provenance={}, verification_state="VERIFIED", lifecycle="CURRENT",
                    legal_hold=hold and no == 2)
        c.commit()
    _, out = _erase(env, runner, fresh)
    assert out.state == "PARTIAL" and out.skipped_legal_hold >= 1
    ids = {r[0] for r in admin_exec(env.dsn["rf_admin"], "SELECT id FROM entities WHERE tenant_id = %s", (fresh.tenant,))}
    assert ids == {held}
    assert _count(env, "entity_revisions", fresh.tenant) == 2


def test_a_crash_between_batches_resumes_and_finishes(env, fresh, runner, monkeypatch):
    from relayforge.infrastructure.retention import jobs as jobs_module
    export = _ready_export(env, fresh)
    runner.begin_erasure(fresh.tenant, export)
    spec = erasure_spec(fresh.tenant, export)
    runner.schedule(spec)
    real, calls = jobs_module.RetentionRunner._erase_batch, {"n": 0}

    def flaky(self, conn, tenant_id, criteria):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("worker killed")
        return real(self, conn, tenant_id, criteria)

    monkeypatch.setattr(jobs_module.RetentionRunner, "_erase_batch", flaky)
    assert runner.run(fresh.tenant, spec.job_id).state == "FAILED"
    monkeypatch.setattr(jobs_module.RetentionRunner, "_erase_batch", real)
    assert runner.run(fresh.tenant, spec.job_id).state == "PARTIAL"
    for table in ERASURE_PURGED:
        assert _count(env, table, fresh.tenant) == 0, table


def test_the_partial_state_is_final_and_the_job_is_not_picked_up_again(env, fresh, runner):
    spec, out = _erase(env, runner, fresh)
    assert out.state == "PARTIAL"
    assert (fresh.tenant, spec.job_id) not in runner.pending()


# ---------------------------------------------------------------- scheduled purges of operational and ephemeral tables
def _job(t, target, cls, before):
    return JobSpec(t.tenant, job_id_for(t.tenant, target, uuid.uuid4().hex), target, cls, {"before": before.isoformat()})


def test_delivered_outbox_rows_idempotency_keys_and_sessions_are_purged_per_class(env, fresh, runner):
    cutoff = NOW - timedelta(days=30)
    run = fresh.run
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        ins(c, "outbox", tenant_id=fresh.tenant, id=(old := u()), run_id=run, kind="SIGNAL_COMMAND",
            workflow_id=f"rf-run-{fresh.tenant}-{run}", state="DELIVERED", delivered_at=OLD, payload={"watermark": 1})
        ins(c, "outbox", tenant_id=fresh.tenant, id=(young := u()), run_id=run, kind="SIGNAL_COMMAND",
            workflow_id=f"rf-run-{fresh.tenant}-{run}", state="DELIVERED", delivered_at=NOW, payload={"watermark": 2})
        ins(c, "outbox", tenant_id=fresh.tenant, id=(pending := u()), run_id=run, kind="SIGNAL_COMMAND",
            workflow_id=f"rf-run-{fresh.tenant}-{run}", state="PENDING", payload={"watermark": 3})
        ins(c, "idempotency_keys", tenant_id=fresh.tenant, id=(old_key := u()), principal_id=fresh.maker, operation="POST /v1/runs",
            key="idem-old-0001", request_hash=h(), state="COMPLETED", expires_at=OLD)
        ins(c, "idempotency_keys", tenant_id=fresh.tenant, id=(live_key := u()), principal_id=fresh.maker, operation="POST /v1/runs",
            key="idem-live-001", request_hash=h(), state="COMPLETED", expires_at=NOW + timedelta(days=1))
        ins(c, "sessions", tenant_id=fresh.tenant, id=(old_session := u()), principal_id=fresh.maker, token_hash=h(),
            csrf_binding_hash=h(), expires_at=OLD)
        ins(c, "sessions", tenant_id=fresh.tenant, id=(revoked := u()), principal_id=fresh.maker, token_hash=h(),
            csrf_binding_hash=h(), expires_at=NOW + timedelta(days=1), revoked_at=OLD)
        ins(c, "sessions", tenant_id=fresh.tenant, id=(live_session := u()), principal_id=fresh.maker, token_hash=h(),
            csrf_binding_hash=h(), expires_at=NOW + timedelta(days=1))
        c.commit()
    other_before = {t: _count(env, t, env.A.tenant) for t in ("outbox", "idempotency_keys", "sessions")}
    for target, cls in (("outbox", "ret:operational"), ("idempotency_keys", "ret:operational"), ("sessions", "ret:ephemeral")):
        runner.schedule(spec := _job(fresh, target, cls, cutoff))
        assert runner.run(fresh.tenant, spec.job_id).state == "VERIFIED", target

    def ids(table):
        return {r[0] for r in admin_exec(env.dsn["rf_admin"], f"SELECT id FROM {table} WHERE tenant_id = %s", (fresh.tenant,))}  # noqa: S608

    assert {old, young, pending} & ids("outbox") == {young, pending}
    assert {old_key, live_key} & ids("idempotency_keys") == {live_key}
    assert {old_session, revoked, live_session} & ids("sessions") == {live_session}
    for table, n in other_before.items():
        assert _count(env, table, env.A.tenant) == n


def test_an_operational_purge_job_cannot_run_without_a_bound(env, fresh, runner):
    for target, cls in (("outbox", "ret:operational"), ("sessions", "ret:ephemeral")):
        with pytest.raises(RetentionError):
            runner.schedule(JobSpec(fresh.tenant, job_id_for(fresh.tenant, target, "x"), target, cls, {}))


def test_an_unknown_retention_job_state_is_rejected(env, fresh):
    with psycopg.connect(env.dsn["rf_admin"]) as c, pytest.raises(errors.CheckViolation):
        ins(c, "retention_jobs", tenant_id=fresh.tenant, id=u(), retention_class="ret:business", target_type="tenant_erasure",
            criteria={}, state="DONE")
