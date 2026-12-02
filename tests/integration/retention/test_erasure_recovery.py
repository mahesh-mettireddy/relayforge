"""RF-B09 under erasure: recovery safeguards and their audit history survive, free text is minimised (RET-05, RET-06,
RET-14, DATA-RET-04, DEPLOYMENT DEP-RB-03 step 4).

Docs name no table for this (a doc gap recorded in plan.ERASURE_RETAINED). The conservative rule: keep every row and
event of the erased tenant, replace the free text `reason` by the marker, keep operator and backup identifiers as the
actor references of the audit trail, and never touch the platform row or another tenant.
"""

import hashlib

import psycopg
import pytest
from dbseed import u
from dbutil import q
from helpers import NOW, admin_exec, scalar
from psycopg import errors

from relayforge.infrastructure.retention import RetentionRunner
from relayforge.infrastructure.retention.plan import (
    ERASURE_RETAINED,
    ERASURE_SCRUBBED,
    SCRUB_MARKER,
    erasure_spec,
)

FREE_TEXT = "restore for customer ACME after ransomware, contact jane.doe@example.org"


@pytest.fixture()
def runner(env):
    return RetentionRunner(env.dsn["rf_admin"], clock=lambda: NOW)


def _mode_row(env, tenant, state="RECONCILE_ONLY", reason=FREE_TEXT):
    rid = u()
    with psycopg.connect(env.dsn["rf_admin"], autocommit=True) as c:
        c.execute("INSERT INTO recovery_mode (id, tenant_id, state) VALUES (%s, %s, 'NORMAL')", (rid, tenant))
        c.execute("UPDATE recovery_mode SET state = 'RECONCILE_ONLY', entered_at = now(), entered_by = 'operator-a', "
                  "backup_id = 'b-7', reason = %s WHERE id = %s", (reason, rid))
        if state == "NORMAL":
            c.execute("UPDATE recovery_mode SET state = 'NORMAL', entered_at = NULL, entered_by = NULL, backup_id = NULL, "
                      "left_at = now(), left_authorized_by = 'operator-b', report_sha256 = %s WHERE id = %s",
                      (hashlib.sha256(b"r").digest(), rid))
    return rid


def _erase(env, runner, t):
    export = u()
    admin_exec(env.dsn["rf_admin"],
               "INSERT INTO audit_exports (tenant_id, id, requested_by, filter, state, expires_at) "
               "VALUES (%s, %s, %s, '{}', 'READY', now() + interval '1 day')", (t.tenant, export, t.maker))
    runner.begin_erasure(t.tenant, export)
    spec = erasure_spec(t.tenant, export)
    runner.schedule(spec)
    return spec, runner.run(t.tenant, spec.job_id)


def _history(env, rid):
    return admin_exec(env.dsn["rf_admin"], "SELECT id, event, to_state, actor, backup_id, reason, db_role FROM recovery_mode_events "
                                           "WHERE recovery_mode_id = %s ORDER BY id", (rid,))


def test_both_recovery_tables_are_retained_and_their_free_text_is_declared_scrubbed():
    assert {"recovery_mode", "recovery_mode_events"} <= set(ERASURE_RETAINED)
    assert set(ERASURE_SCRUBBED) <= set(ERASURE_RETAINED)
    assert "Doc gap" in ERASURE_RETAINED["recovery_mode"]


def test_erasure_keeps_the_recovery_rows_and_history_countable_and_redacts_only_the_reason(env, fresh, runner):
    rid = _mode_row(env, fresh.tenant)
    before = _history(env, rid)
    assert [r[1] for r in before] == ["SEED", "ENTER"] and before[1][5] == FREE_TEXT
    spec, out = _erase(env, runner, fresh)
    assert out.state == "PARTIAL" and out.scope is not None and out.scope["scrubbed"] == sorted(ERASURE_SCRUBBED)
    after = _history(env, rid)
    # nothing deleted: the original events keep id, kind, state, actor, backup and role. The scrub adds one REVISE event.
    assert [r[:5] + r[6:] for r in after[:2]] == [r[:5] + r[6:] for r in before]
    assert [r[1] for r in after] == ["SEED", "ENTER", "REVISE"]
    assert all(r[5] in (None, SCRUB_MARKER) for r in after), after
    assert after[1][3] == "operator-a" and after[1][4] == "b-7"
    row = admin_exec(env.dsn["rf_admin"], "SELECT state, reason, entered_by, backup_id FROM recovery_mode WHERE id = %s", (rid,))
    assert row == [("RECONCILE_ONLY", SCRUB_MARKER, "operator-a", "b-7")], "the tenant stays blocked and its evidence stays"
    text = str(admin_exec(env.dsn["rf_admin"], "SELECT to_jsonb(e) FROM recovery_mode_events e WHERE tenant_id = %s", (fresh.tenant,)))
    assert "ACME" not in text and "jane.doe" not in text
    jobs = scalar(env.dsn["rf_admin"], "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'retention.job.completed' "
                  "AND data->'scrubbed' ? 'recovery_mode_events'", (fresh.tenant,))
    assert jobs == 1
    again = runner.run(fresh.tenant, spec.job_id)
    assert (again.state, again.rows_affected) == ("PARTIAL", out.rows_affected)
    assert len(_history(env, rid)) == 3, "a rerun adds nothing"
    with psycopg.connect(env.dsn["rf_admin"], autocommit=True) as c:  # clean up
        c.execute("UPDATE recovery_mode SET state = 'NORMAL', entered_at = NULL, entered_by = NULL, backup_id = NULL, "
                  "left_at = now(), left_authorized_by = 'cleanup', report_sha256 = '\\x00' WHERE id = %s", (rid,))


def test_the_platform_safeguard_and_other_tenants_are_untouched_and_still_block_dispatch_reads(env, fresh, runner):
    other_rid = _mode_row(env, env.B.tenant)
    rid = _mode_row(env, fresh.tenant)
    with psycopg.connect(env.dsn["rf_admin"], autocommit=True) as c:
        c.execute("UPDATE recovery_mode SET state = 'RECONCILE_ONLY', entered_at = now(), entered_by = 'operator-p', "
                  "backup_id = 'b-p', reason = 'platform restore secret' WHERE tenant_id IS NULL")
    platform_before = admin_exec(env.dsn["rf_admin"], "SELECT * FROM recovery_mode WHERE tenant_id IS NULL")
    platform_events = scalar(env.dsn["rf_admin"], "SELECT count(*) FROM recovery_mode_events WHERE tenant_id IS NULL")
    other_before = _history(env, other_rid)
    try:
        _erase(env, runner, fresh)
        assert admin_exec(env.dsn["rf_admin"], "SELECT * FROM recovery_mode WHERE tenant_id IS NULL") == platform_before
        assert scalar(env.dsn["rf_admin"], "SELECT count(*) FROM recovery_mode_events WHERE tenant_id IS NULL") == platform_events
        assert _history(env, other_rid) == other_before and other_before[1][5] == FREE_TEXT, "another tenant is not redacted"
        for role in ("rf_worker", "rf_api"):
            for tenant in (fresh.tenant, env.A.tenant):
                assert q(env.dsn[role], "SELECT state FROM recovery_mode WHERE tenant_id IS NULL", tenant=tenant) == [("RECONCILE_ONLY",)]
        # the erasure job role is the only writer, and it cannot lift the mode
        with psycopg.connect(env.dsn["rf_admin"], autocommit=True) as c, pytest.raises(errors.CheckViolation):
            c.execute("UPDATE recovery_mode SET state = 'NORMAL', entered_at = NULL, entered_by = NULL, backup_id = NULL "
                      "WHERE tenant_id IS NULL")
    finally:
        with psycopg.connect(env.dsn["rf_admin"], autocommit=True) as c:
            for where in ("tenant_id IS NULL", f"id = '{other_rid}'", f"id = '{rid}'"):
                c.execute("UPDATE recovery_mode SET state = 'NORMAL', entered_at = NULL, entered_by = NULL, backup_id = NULL, "  # noqa: S608
                          "left_at = now(), left_authorized_by = 'cleanup', report_sha256 = '\\x00' WHERE " + where)


def test_history_stays_append_only_after_erasure_and_the_redaction_is_not_open_to_other_writers(env, fresh, runner):
    rid = _mode_row(env, fresh.tenant, state="NORMAL")
    _erase(env, runner, fresh)
    with psycopg.connect(env.dsn["rf_admin"], autocommit=True) as c:
        for stmt in ("UPDATE recovery_mode_events SET reason = 'x'", "UPDATE recovery_mode_events SET reason = '[erased]'",
                     "UPDATE recovery_mode_events SET actor = 'x', reason = '[erased]'", "DELETE FROM recovery_mode_events",
                     "TRUNCATE recovery_mode_events"):
            with pytest.raises(errors.IntegrityConstraintViolation):
                c.execute(stmt)
    assert all(r[5] in (None, SCRUB_MARKER) for r in _history(env, rid))
    for role in ("rf_worker", "rf_api"):
        with pytest.raises(errors.InsufficientPrivilege):
            q(env.dsn[role], "UPDATE recovery_mode_events SET reason = '[erased]'", tenant=fresh.tenant)


def test_the_exact_redaction_is_refused_without_a_running_erasure_job_of_that_tenant_and_for_the_platform(env, fresh):
    rid = _mode_row(env, fresh.tenant, state="NORMAL")
    job = fresh.retention_job  # a seeded job of the same tenant that is not a RUNNING tenant_erasure job
    with psycopg.connect(env.dsn["rf_admin"], autocommit=True) as c:
        with pytest.raises(errors.IntegrityConstraintViolation):
            c.execute("UPDATE recovery_mode_events SET reason = '[erased]' WHERE recovery_mode_id = %s AND reason IS NOT NULL", (rid,))
        with c.transaction():  # a gate for the right tenant but the wrong job type still does not open it
            c.execute("SELECT set_config('app.retention_job_id', %s, true)", (str(job),))
            with pytest.raises(errors.IntegrityConstraintViolation):
                c.execute("UPDATE recovery_mode_events SET reason = '[erased]' WHERE recovery_mode_id = %s AND reason IS NOT NULL", (rid,))
        assert c.execute("SELECT count(*) FROM recovery_mode_events WHERE recovery_mode_id = %s AND reason = %s",
                         (rid, FREE_TEXT)).fetchone() == (2,)
        with c.transaction():  # the platform history has tenant_id NULL and is never redactable
            c.execute("SELECT set_config('app.retention_job_id', %s, true)", (str(job),))
            with pytest.raises(errors.IntegrityConstraintViolation):
                c.execute("UPDATE recovery_mode_events SET reason = '[erased]' WHERE tenant_id IS NULL AND reason IS NOT NULL")
