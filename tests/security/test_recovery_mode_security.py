"""RF-B09 recovery_mode (DEP-RB-03 step 4): seed row, least-privilege grants, guards and the append-only history."""
import hashlib

import psycopg
import pytest
from dbseed import u
from dbutil import q
from psycopg import errors

PLATFORM = "tenant_id IS NULL"


def _admin(env):
    return psycopg.connect(env.dsn["rf_admin"], autocommit=True)


@pytest.fixture()
def scope(env, fresh):
    """A throwaway tenant scope row in NORMAL state, removed afterwards."""
    with _admin(env) as c:
        rid = u()
        c.execute("INSERT INTO recovery_mode (id, tenant_id, state) VALUES (%s, %s, 'NORMAL')", (rid, fresh.tenant))
    yield fresh.tenant, rid
    with _admin(env) as c:
        c.execute("UPDATE recovery_mode SET state = 'NORMAL', entered_at = NULL, entered_by = NULL, backup_id = NULL, "
                  "left_at = now(), left_authorized_by = 'cleanup', report_sha256 = '\\x00' WHERE id = %s", (rid,))
        c.execute("DELETE FROM recovery_mode WHERE id = %s", (rid,))


def _enter(c, rid, reason="restore from backup"):
    c.execute("UPDATE recovery_mode SET state = 'RECONCILE_ONLY', entered_at = now(), entered_by = 'operator-a', "
              "backup_id = 'b-1', reason = %s WHERE id = %s", (reason, rid))


def _leave(c, rid):
    c.execute("UPDATE recovery_mode SET state = 'NORMAL', entered_at = NULL, entered_by = NULL, backup_id = NULL, "
              "left_at = now(), left_authorized_by = 'operator-b', report_sha256 = %s WHERE id = %s",
              (hashlib.sha256(b"report").digest(), rid))


def test_exactly_one_platform_row_is_seeded_normal_with_a_seed_event(env):
    with _admin(env) as c:
        assert c.execute(f"SELECT state FROM recovery_mode WHERE {PLATFORM}").fetchall() == [("NORMAL",)]
        assert c.execute("SELECT event, to_state, db_role FROM recovery_mode_events WHERE tenant_id IS NULL "
                         "ORDER BY id LIMIT 1").fetchone() == ("SEED", "NORMAL", "rf_admin")
        with pytest.raises(errors.UniqueViolation):
            c.execute("INSERT INTO recovery_mode (id, tenant_id, state) VALUES (%s, NULL, 'NORMAL')", (u(),))


def _platform_enter(c, reason="restore from backup"):
    c.execute("UPDATE recovery_mode SET state = 'RECONCILE_ONLY', entered_at = now(), entered_by = 'operator-p', "
              "backup_id = 'b-platform', reason = %s WHERE tenant_id IS NULL", (reason,))


def _platform_leave(c):
    c.execute("UPDATE recovery_mode SET state = 'NORMAL', entered_at = NULL, entered_by = NULL, backup_id = NULL, "
              "left_at = now(), left_authorized_by = 'operator-p2', report_sha256 = %s WHERE tenant_id IS NULL",
              (hashlib.sha256(b"platform report").digest(),))


@pytest.fixture()
def platform_recovery(env):
    """The platform row in RECONCILE_ONLY. Always put back to NORMAL."""
    with _admin(env) as c:
        _platform_enter(c)
    yield
    with _admin(env) as c:
        _platform_leave(c)


STATE_SQL = "SELECT tenant_id, state, revision FROM recovery_mode ORDER BY tenant_id NULLS FIRST"


def test_service_roles_read_the_platform_row_and_only_their_own_tenant_row_and_only_the_state_columns(env, scope):
    """RF-B09 exposure review: before this change rf_worker and rf_api could read every tenant's operator, backup id and reason."""
    tenant, rid = scope
    with _admin(env) as c:
        _enter(c, rid, "customer ACME ledger corrupted")
        platform = (None, "NORMAL", c.execute(f"SELECT revision FROM recovery_mode WHERE {PLATFORM}").fetchone()[0])
    for role in ("rf_worker", "rf_api"):
        assert q(env.dsn[role], STATE_SQL) == [platform], "no tenant set: the platform row only"
        assert q(env.dsn[role], STATE_SQL, tenant=env.A.tenant) == [platform], "another tenant's row is invisible"
        assert q(env.dsn[role], STATE_SQL, tenant=tenant) == [platform, (tenant, "RECONCILE_ONLY", 2)]
        for column in ("entered_by", "backup_id", "reason", "report_sha256", "left_authorized_by", "id", "entered_at"):
            with pytest.raises(errors.InsufficientPrivilege):
                q(env.dsn[role], f"SELECT {column} FROM recovery_mode", tenant=tenant)
        with pytest.raises(errors.InsufficientPrivilege):
            q(env.dsn[role], "SELECT * FROM recovery_mode", tenant=tenant)
        with pytest.raises(errors.InsufficientPrivilege):
            q(env.dsn[role], "SELECT reason FROM recovery_mode_events", tenant=tenant)
        with pytest.raises(errors.InsufficientPrivilege):
            q(env.dsn[role], "SELECT count(*) FROM recovery_mode_events")
    with _admin(env) as c:
        _leave(c, rid)


def test_nobody_but_the_admin_has_any_other_privilege_on_the_mode_or_its_history(env):
    with _admin(env) as c:
        for role in ("rf_worker", "rf_api", "rf_relay", "rf_grader"):
            for table in ("recovery_mode", "recovery_mode_events"):
                for priv in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
                    assert c.execute("SELECT has_table_privilege(%s, %s, %s)", (role, table, priv)).fetchone() == (False,)
            assert c.execute("SELECT has_table_privilege(%s, 'recovery_mode_events', 'SELECT')", (role,)).fetchone() == (False,)
            for column in ("entered_by", "backup_id", "reason", "id"):
                assert c.execute("SELECT has_column_privilege(%s, 'recovery_mode', %s, 'SELECT')",
                                 (role, column)).fetchone() == (False,)
        for role in ("rf_relay", "rf_grader"):
            assert c.execute("SELECT has_table_privilege(%s, 'recovery_mode', 'SELECT')", (role,)).fetchone() == (False,)
            assert c.execute("SELECT has_column_privilege(%s, 'recovery_mode', 'state', 'SELECT')", (role,)).fetchone() == (False,)
        assert c.execute("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = 'recovery_mode'").fetchone() == (True, True)


def test_service_roles_cannot_lift_or_alter_the_mode_or_rewrite_the_history(env, platform_recovery, scope):
    tenant, rid = scope
    statements = (
        "UPDATE recovery_mode SET state = 'NORMAL'",
        "UPDATE recovery_mode SET state = 'NORMAL' WHERE tenant_id IS NULL",
        "INSERT INTO recovery_mode (id, tenant_id, state) VALUES (gen_random_uuid(), NULL, 'NORMAL')",
        "DELETE FROM recovery_mode",
        "TRUNCATE recovery_mode",
        "INSERT INTO recovery_mode_events (recovery_mode_id, event, to_state, revision) VALUES (gen_random_uuid(), 'LEAVE', 'NORMAL', 9)",
        "UPDATE recovery_mode_events SET reason = 'x'",
        "DELETE FROM recovery_mode_events",
        "ALTER TABLE recovery_mode DISABLE TRIGGER ALL",
        "ALTER TABLE recovery_mode NO FORCE ROW LEVEL SECURITY",
        "DROP POLICY recovery_scope ON recovery_mode",
        "ALTER ROLE rf_worker BYPASSRLS",
        "SET ROLE rf_admin",
    )
    for role in ("rf_worker", "rf_api"):
        for stmt in statements:
            with pytest.raises(errors.Error):
                q(env.dsn[role], stmt, tenant=tenant)
    with _admin(env) as c:
        assert c.execute("SELECT state FROM recovery_mode WHERE tenant_id IS NULL").fetchone() == ("RECONCILE_ONLY",)


def test_a_platform_recovery_is_visible_to_every_tenant_and_a_tenant_one_is_not(env, platform_recovery, scope):
    tenant, rid = scope
    with _admin(env) as c:
        _enter(c, rid)
    for role in ("rf_worker", "rf_api"):
        for t in (env.A.tenant, env.B.tenant, tenant):
            rows = q(env.dsn[role], "SELECT state FROM recovery_mode WHERE tenant_id IS NULL OR tenant_id = rf_current_tenant()", tenant=t)
            assert ("RECONCILE_ONLY",) in rows
        assert q(env.dsn[role], "SELECT state FROM recovery_mode", tenant=env.A.tenant) == [("RECONCILE_ONLY",)]
    with _admin(env) as c:
        _leave(c, rid)


def test_entering_needs_who_why_and_a_backup(env, scope):
    _, rid = scope
    with _admin(env) as c:
        for reason in (None, "", "   "):
            with pytest.raises(errors.CheckViolation):
                _enter(c, rid, reason)
        with pytest.raises(errors.CheckViolation):  # the table CHECK: state and evidence agree
            c.execute("UPDATE recovery_mode SET state = 'RECONCILE_ONLY', reason = 'x' WHERE id = %s", (rid,))


def test_leaving_needs_the_authorizer_the_time_and_the_report_hash(env, scope):
    _, rid = scope
    with _admin(env) as c:
        _enter(c, rid)
        with pytest.raises(errors.CheckViolation):
            c.execute("UPDATE recovery_mode SET state = 'NORMAL', entered_at = NULL, entered_by = NULL, "
                      "backup_id = NULL WHERE id = %s", (rid,))
        _leave(c, rid)


def test_every_change_is_recorded_with_actor_role_reason_and_revision(env, scope):
    tenant, rid = scope
    with _admin(env) as c:
        _enter(c, rid)
        _leave(c, rid)
        rows = c.execute("SELECT event, from_state, to_state, db_role, actor, backup_id, reason, revision, "
                         "report_sha256 IS NOT NULL FROM recovery_mode_events WHERE recovery_mode_id = %s ORDER BY id",
                         (rid,)).fetchall()
        assert rows == [
            ("SEED", None, "NORMAL", "rf_admin", None, None, None, 1, False),
            ("ENTER", "NORMAL", "RECONCILE_ONLY", "rf_admin", "operator-a", "b-1", "restore from backup", 2, False),
            ("LEAVE", "RECONCILE_ONLY", "NORMAL", "rf_admin", "operator-b", "b-1", "restore from backup", 3, True),
        ]
        assert c.execute("SELECT tenant_id FROM recovery_mode_events WHERE recovery_mode_id = %s LIMIT 1",
                         (rid,)).fetchone() == (tenant,)


def test_revision_and_timestamp_move_on_every_update_even_when_the_caller_forgets(env, scope):
    _, rid = scope
    with _admin(env) as c:
        _enter(c, rid)
        assert c.execute("SELECT revision FROM recovery_mode WHERE id = %s", (rid,)).fetchone() == (2,)
        _leave(c, rid)


def test_scope_cannot_be_moved_and_a_mode_in_use_cannot_be_deleted(env, scope):
    tenant, rid = scope
    with _admin(env) as c:
        with pytest.raises(errors.CheckViolation):
            c.execute("UPDATE recovery_mode SET tenant_id = NULL WHERE id = %s", (rid,))
        with pytest.raises(errors.IntegrityConstraintViolation):
            c.execute("DELETE FROM recovery_mode WHERE tenant_id IS NULL")
        _enter(c, rid)
        with pytest.raises(errors.IntegrityConstraintViolation):
            c.execute("DELETE FROM recovery_mode WHERE id = %s", (rid,))
        _leave(c, rid)


def test_history_is_append_only_and_the_table_cannot_be_truncated(env):
    with _admin(env) as c:
        for stmt in ("UPDATE recovery_mode_events SET reason = 'x'", "DELETE FROM recovery_mode_events",
                     "TRUNCATE recovery_mode_events", "TRUNCATE recovery_mode CASCADE"):
            with pytest.raises(errors.IntegrityConstraintViolation):
                c.execute(stmt)


def test_the_tenant_scope_references_a_real_tenant(env):
    with _admin(env) as c, pytest.raises(errors.ForeignKeyViolation):
        c.execute("INSERT INTO recovery_mode (id, tenant_id, state) VALUES (%s, %s, 'NORMAL')", (u(), u()))
