"""Purge jobs on the production schema (T25 part, DATA-RET-04, DATA-RET-05, DATA-IMM-01, TASK-46).

Covers the retention gate, tenant scoping, legal hold, idempotency, resume after a crash, verification and audit.
"""

import json
import uuid
from datetime import timedelta

import psycopg
import pytest
from dbseed import ins, u
from helpers import (
    CUTOFF,
    NOW,
    OLD,
    RECENT,
    add_artifact,
    add_run,
    add_run_events,
    admin_exec,
    bare_tenant,
    scalar,
)
from psycopg import errors

from relayforge.infrastructure.retention import JobSpec, RetentionError, RetentionRunner
from relayforge.infrastructure.retention import jobs as jobs_module
from relayforge.infrastructure.retention.plan import erasure_spec, job_id_for

BEFORE = CUTOFF.isoformat()


def spec(t, target: str, cls: str, **criteria) -> JobSpec:
    token = uuid.uuid4().hex
    return JobSpec(t.tenant, job_id_for(t.tenant, target, token), target, cls, criteria or {"before": BEFORE})


@pytest.fixture()
def runner(env):
    return RetentionRunner(env.dsn["rf_admin"], clock=lambda: NOW)


def job_row(env, t, job_id):
    return admin_exec(
        env.dsn["rf_admin"],
        "SELECT state, attempts, rows_affected, last_error_code, legal_hold_checked_at, verified_at "
        "FROM retention_jobs WHERE tenant_id = %s AND id = %s", (t.tenant, job_id))[0]


def audit_types(env, t, job_id):
    rows = admin_exec(
        env.dsn["rf_admin"],
        "SELECT event_type FROM audit_events WHERE tenant_id = %s AND data->>'job_id' = %s ORDER BY occurred_at, event_type",
        (t.tenant, str(job_id)))
    return sorted(r[0] for r in rows)


# ---------------------------------------------------------------- the gate itself (DATA-IMM-01, A2-26)
def test_gate_rejects_delete_without_running_job(env, fresh):
    for role in ("rf_admin", "rf_worker", "rf_api"):
        with psycopg.connect(env.dsn[role]) as c:
            c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(fresh.tenant),))
            with pytest.raises((errors.InsufficientPrivilege, errors.IntegrityError)):
                c.execute("DELETE FROM audit_events WHERE tenant_id = %s", (fresh.tenant,))
    assert scalar(env.dsn["rf_admin"], "SELECT count(*) FROM audit_events WHERE tenant_id = %s", (fresh.tenant,)) >= 1


def test_gate_rejects_scheduled_job_and_job_of_other_tenant(env, fresh, runner):
    own = spec(fresh, "audit_events", "ret:audit")
    runner.schedule(own)  # SCHEDULED, not RUNNING
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute("SELECT set_config('app.retention_job_id', %s, true)", (str(own.job_id),))
        with pytest.raises(errors.IntegrityError):
            c.execute("DELETE FROM audit_events WHERE tenant_id = %s", (fresh.tenant,))
    other = env.A
    other_job = u()
    admin_exec(env.dsn["rf_admin"],
               "INSERT INTO retention_jobs (tenant_id, id, retention_class, target_type, criteria, state) "
               "VALUES (%s, %s, 'ret:audit', 'audit_events', '{}', 'RUNNING')", (other.tenant, other_job))
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute("SELECT set_config('app.retention_job_id', %s, true)", (str(other_job),))
        with pytest.raises(errors.IntegrityError):
            c.execute("DELETE FROM audit_events WHERE tenant_id = %s", (fresh.tenant,))


# ---------------------------------------------------------------- run events and the retention floor
def test_run_events_purge_sets_floor_keeps_recent_and_other_tenants(env, fresh, runner):
    other_before = scalar(env.dsn["rf_admin"], "SELECT count(*) FROM run_events WHERE tenant_id = %s", (env.B.tenant,))
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        done = add_run(c, fresh, "COMPLETED")
        add_run_events(c, fresh, done, [OLD, OLD, OLD, RECENT, RECENT])
        live = add_run(c, fresh, "EXECUTING")
        add_run_events(c, fresh, live, [OLD, OLD])
        c.commit()
    job = spec(fresh, "run_events", "ret:operational")
    runner.schedule(job)
    out = runner.run(fresh.tenant, job.job_id)
    assert (out.state, out.rows_affected) == ("VERIFIED", 3)
    left = admin_exec(env.dsn["rf_admin"], "SELECT sequence FROM run_events WHERE tenant_id = %s AND run_id = %s ORDER BY 1",
                      (fresh.tenant, done))
    assert [r[0] for r in left] == [4, 5]
    assert scalar(env.dsn["rf_admin"], "SELECT event_retention_floor FROM runs WHERE tenant_id = %s AND id = %s",
                  (fresh.tenant, done)) == 3
    assert scalar(env.dsn["rf_admin"], "SELECT count(*) FROM run_events WHERE tenant_id = %s AND run_id = %s",
                  (fresh.tenant, live)) == 2, "a run that is not terminal keeps its events"
    assert scalar(env.dsn["rf_admin"], "SELECT count(*) FROM run_events WHERE tenant_id = %s", (env.B.tenant,)) == other_before
    state, attempts, rows, err, checked, verified = job_row(env, fresh, job.job_id)
    assert (state, attempts, rows, err) == ("VERIFIED", 1, 3, None)
    assert checked is not None and verified is not None
    assert audit_types(env, fresh, job.job_id) == [
        "retention.job.completed", "retention.job.scheduled", "retention.job.started"]


def test_rerun_of_verified_job_is_a_noop(env, fresh, runner):
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        done = add_run(c, fresh, "COMPLETED")
        add_run_events(c, fresh, done, [OLD, OLD])
        c.commit()
    job = spec(fresh, "run_events", "ret:operational")
    assert runner.schedule(job) is True
    assert runner.schedule(job) is False, "scheduling the same job twice inserts one row"
    first = runner.run(fresh.tenant, job.job_id)
    second = runner.run(fresh.tenant, job.job_id)
    assert first.rows_affected == second.rows_affected == 2
    assert job_row(env, fresh, job.job_id)[1] == 1, "no second attempt was counted"
    assert len(audit_types(env, fresh, job.job_id)) == 3


def test_tenant_events_purge_sets_tenant_floor(env, runner):
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        tenant = bare_tenant(c)
        for seq, when in ((1, OLD), (2, OLD), (3, RECENT)):
            ins(c, "tenant_events", tenant_id=tenant, sequence=seq, event_id=u(), type="activation.changed",
                subject_type="ACTIVATION", subject_id=u(), occurred_at=when)
        c.commit()
    job = JobSpec(tenant, u(), "tenant_events", "ret:operational", {"before": BEFORE})
    runner.schedule(job)
    out = runner.run(tenant, job.job_id)
    assert (out.state, out.rows_affected) == ("VERIFIED", 2)
    assert scalar(env.dsn["rf_admin"], "SELECT event_retention_floor FROM tenants WHERE id = %s", (tenant,)) == 2
    left = admin_exec(env.dsn["rf_admin"], "SELECT sequence FROM tenant_events WHERE tenant_id = %s", (tenant,))
    assert [r[0] for r in left] == [3]


# ---------------------------------------------------------------- artifacts and legal hold (DATA-ART-05, DATA-RET-04)
def test_artifact_expiry_skips_legal_hold_and_reports_it(env, fresh, runner):
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        gone = add_artifact(c, fresh, expires_at=OLD, body=b"12345")
        held = add_artifact(c, fresh, expires_at=OLD, hold=True)
        alive = add_artifact(c, fresh, expires_at=NOW + timedelta(days=365))
        no_ttl = add_artifact(c, fresh, expires_at=None)
        c.execute("UPDATE tenant_storage_usage SET bytes_used = 100, artifact_count = 4 WHERE tenant_id = %s",
                  (fresh.tenant,))
        c.commit()
    job = spec(fresh, "artifacts", "ret:artifact")
    runner.schedule(job)
    out = runner.run(fresh.tenant, job.job_id)
    assert (out.state, out.rows_affected, out.skipped_legal_hold) == ("VERIFIED", 1, 1)
    states = dict(admin_exec(env.dsn["rf_admin"], "SELECT id, state FROM artifacts WHERE tenant_id = %s", (fresh.tenant,)))
    assert states[gone] == "DELETED" and states[held] == states[alive] == states[no_ttl] == "ACTIVE"
    blobs = {r[0] for r in admin_exec(env.dsn["rf_admin"], "SELECT artifact_id FROM artifact_blobs WHERE tenant_id = %s",
                                      (fresh.tenant,))}
    assert gone not in blobs and {held, alive, no_ttl} <= blobs
    assert scalar(env.dsn["rf_admin"], "SELECT deleted_at IS NOT NULL FROM artifacts WHERE tenant_id = %s AND id = %s",
                  (fresh.tenant, gone))
    assert admin_exec(env.dsn["rf_admin"], "SELECT bytes_used, artifact_count FROM tenant_storage_usage WHERE tenant_id = %s",
                      (fresh.tenant,))[0] == (95, 3)
    data = scalar(env.dsn["rf_admin"], "SELECT data FROM audit_events WHERE tenant_id = %s AND event_type = "
                  "'retention.job.completed' AND data->>'job_id' = %s", (fresh.tenant, str(job.job_id)))
    assert data["skipped_legal_hold"] == 1 and data["rows_affected"] == 1
    assert "synthetic" not in json.dumps(data)


# ---------------------------------------------------------------- audit purge (ret:audit)
def test_audit_purge_deletes_only_old_rows_of_its_tenant_through_the_gate(env, fresh, runner):
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        for when in (OLD, OLD, RECENT):
            ins(c, "audit_events", tenant_id=fresh.tenant, id=u(), event_type="run.created", actor_kind="SYSTEM",
                occurred_at=when)
        c.commit()
    b_before = scalar(env.dsn["rf_admin"], "SELECT count(*) FROM audit_events WHERE tenant_id = %s", (env.B.tenant,))
    job = spec(fresh, "audit_events", "ret:audit")
    runner.schedule(job)
    out = runner.run(fresh.tenant, job.job_id)
    assert out.state == "VERIFIED" and out.rows_affected >= 2
    assert scalar(env.dsn["rf_admin"], "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND occurred_at < %s",
                  (fresh.tenant, CUTOFF)) == 0
    assert scalar(env.dsn["rf_admin"], "SELECT count(*) FROM audit_events WHERE tenant_id = %s", (env.B.tenant,)) == b_before
    assert "retention.job.completed" in audit_types(env, fresh, job.job_id)


def test_audit_purge_is_blocked_while_the_tenant_has_a_legal_hold(env, fresh, runner):
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        add_artifact(c, fresh, expires_at=None, hold=True)
        ins(c, "audit_events", tenant_id=fresh.tenant, id=u(), event_type="run.created", actor_kind="SYSTEM",
            occurred_at=OLD)
        c.commit()
    job = spec(fresh, "audit_events", "ret:audit")
    runner.schedule(job)
    out = runner.run(fresh.tenant, job.job_id)
    assert (out.state, out.rows_affected) == ("VERIFIED", 0)
    assert out.skipped_legal_hold >= 1
    assert scalar(env.dsn["rf_admin"], "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND occurred_at < %s",
                  (fresh.tenant, CUTOFF)) >= 1


# ---------------------------------------------------------------- resume, retry, failure
def test_job_resumes_after_a_crash_between_batches(env, fresh, runner, monkeypatch):
    monkeypatch.setattr(jobs_module, "BATCH_SIZE", 2)
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        done = add_run(c, fresh, "FAILED")
        add_run_events(c, fresh, done, [OLD] * 5)
        c.commit()
    job = spec(fresh, "run_events", "ret:operational")
    runner.schedule(job)
    real = RetentionRunner._purge_batch
    calls = {"n": 0}

    def crash_on_second(self, *a, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("simulated crash with a row value: CONFIDENTIAL")
        return real(self, *a, **k)

    monkeypatch.setattr(RetentionRunner, "_purge_batch", crash_on_second)
    failed = runner.run(fresh.tenant, job.job_id)
    assert (failed.state, failed.rows_affected, failed.error_code) == ("FAILED", 2, "RETENTION_UNEXPECTED")
    state, attempts, rows, err, *_ = job_row(env, fresh, job.job_id)
    assert (state, attempts, rows, err) == ("FAILED", 1, 2, "RETENTION_UNEXPECTED")
    assert "CONFIDENTIAL" not in err, "the error text never reaches the table"
    assert (fresh.tenant, job.job_id) in runner.pending()

    monkeypatch.setattr(RetentionRunner, "_purge_batch", real)
    resumed = runner.run(fresh.tenant, job.job_id)
    assert (resumed.state, resumed.rows_affected) == ("VERIFIED", 5)
    assert job_row(env, fresh, job.job_id)[1] == 2
    assert scalar(env.dsn["rf_admin"], "SELECT event_retention_floor FROM runs WHERE tenant_id = %s AND id = %s",
                  (fresh.tenant, done)) == 5
    assert audit_types(env, fresh, job.job_id).count("retention.job.failed") == 1


def test_job_left_running_by_a_crash_is_picked_up(env, fresh, runner):
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        done = add_run(c, fresh, "COMPLETED")
        add_run_events(c, fresh, done, [OLD])
        c.commit()
    job = spec(fresh, "run_events", "ret:operational")
    runner.schedule(job)
    admin_exec(env.dsn["rf_admin"], "UPDATE retention_jobs SET state = 'RUNNING', attempts = 1 "
               "WHERE tenant_id = %s AND id = %s", (fresh.tenant, job.job_id))
    assert (fresh.tenant, job.job_id) in runner.pending()
    assert runner.run(fresh.tenant, job.job_id).state == "VERIFIED"


def test_attempts_are_bounded(env, fresh, runner):
    job = spec(fresh, "run_events", "ret:operational")
    runner.schedule(job)
    admin_exec(env.dsn["rf_admin"], "UPDATE retention_jobs SET state = 'FAILED', attempts = 5 "
               "WHERE tenant_id = %s AND id = %s", (fresh.tenant, job.job_id))
    assert (fresh.tenant, job.job_id) not in runner.pending()
    with pytest.raises(RetentionError) as err:
        runner.run(fresh.tenant, job.job_id)
    assert err.value.code == "MAX_ATTEMPTS_REACHED"


def test_a_job_cannot_run_twice_at_once(env, fresh, runner):
    job = spec(fresh, "run_events", "ret:operational")
    runner.schedule(job)
    with psycopg.connect(env.dsn["rf_admin"]) as holder:
        holder.execute("SELECT pg_advisory_lock(%s)", (job.job_id.int & 0x7FFFFFFFFFFFFFFF,))
        holder.commit()
        with pytest.raises(RetentionError) as err:
            runner.run(fresh.tenant, job.job_id)
    assert err.value.code == "JOB_BUSY"


def test_unbounded_or_mismatched_jobs_are_rejected_at_scheduling(env, fresh, runner):
    before = scalar(env.dsn["rf_admin"], "SELECT count(*) FROM retention_jobs WHERE tenant_id = %s", (fresh.tenant,))
    for bad in (
        JobSpec(fresh.tenant, u(), "run_events", "ret:operational", {}),
        JobSpec(fresh.tenant, u(), "run_events", "ret:operational", {"before": "2030-01-01T00:00:00"}),
        JobSpec(fresh.tenant, u(), "run_events", "ret:audit", {"before": BEFORE}),
        JobSpec(fresh.tenant, u(), "everything", "ret:audit", {"before": BEFORE}),
    ):
        with pytest.raises(RetentionError):
            runner.schedule(bad)
    assert scalar(env.dsn["rf_admin"], "SELECT count(*) FROM retention_jobs WHERE tenant_id = %s", (fresh.tenant,)) == before


# ---------------------------------------------------------------- erasure (deletion job)
def test_erasure_needs_deleting_tenant_and_a_ready_export_and_keeps_held_data(env, fresh, runner):
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        plain = add_artifact(c, fresh, expires_at=None, body=b"personal")
        held = add_artifact(c, fresh, expires_at=None, hold=True)
        export_artifact = add_artifact(c, fresh, expires_at=None, kind="EXPORT")
        c.commit()
    export_id = u()
    admin_exec(env.dsn["rf_admin"],
               "INSERT INTO audit_exports (tenant_id, id, requested_by, filter, state, expires_at) "
               "VALUES (%s, %s, %s, '{}', 'REQUESTED', now() + interval '1 day')", (fresh.tenant, export_id, fresh.maker))
    job = erasure_spec(fresh.tenant, export_id)
    runner.schedule(job)

    out = runner.run(fresh.tenant, job.job_id)
    assert (out.state, out.error_code) == ("FAILED", "TENANT_NOT_DELETING")

    admin_exec(env.dsn["rf_admin"], "UPDATE tenants SET status = 'DELETING' WHERE id = %s", (fresh.tenant,))
    out = runner.run(fresh.tenant, job.job_id)
    assert (out.state, out.error_code) == ("FAILED", "EXPORT_NOT_READY")
    assert scalar(env.dsn["rf_admin"], "SELECT count(*) FROM artifact_blobs WHERE tenant_id = %s AND artifact_id = %s",
                  (fresh.tenant, plain)) == 1, "nothing is erased before the export is ready"

    admin_exec(env.dsn["rf_admin"], "UPDATE audit_exports SET state = 'READY' WHERE tenant_id = %s AND id = %s",
               (fresh.tenant, export_id))
    out = runner.run(fresh.tenant, job.job_id)
    # the two artifacts of the seed are erased as well; erasure never reports VERIFIED (B-11)
    assert (out.state, out.skipped_legal_hold) == ("PARTIAL", 1)
    assert out.scope is not None and "audit_events" in out.scope["retained"] and "temporal_history" in out.scope["external_not_covered"]
    states = dict(admin_exec(env.dsn["rf_admin"], "SELECT id, state FROM artifacts WHERE tenant_id = %s", (fresh.tenant,)))
    assert states[plain] == "DELETED" and states[held] == "ACTIVE" and states[export_artifact] == "ACTIVE"
    assert audit_types(env, fresh, job.job_id).count("retention.job.failed") == 2
