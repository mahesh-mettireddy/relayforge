"""SPK-03 / T06 evidence: PostgreSQL roles, grants and row-level security.

Runs against a real PostgreSQL (CI service container). Skips nothing silently: if
SPK03_ADMIN_DSN is unset the whole module errors, so a missing database is never a pass.

The expectations come from docs/DATA_MODEL.md (DATA-RLS-01..09, DATA-ROL-01..05) and
docs/reviews/round-A/A2-design-critic-contracts.md A2-01, not from observed behaviour.
"""
import os
import pathlib
import secrets
import uuid

import psycopg
import pytest
from psycopg import errors, sql
from psycopg_pool import ConnectionPool

HERE = pathlib.Path(__file__).parent
ROLES = ["rf_api", "rf_worker", "rf_relay", "rf_grader"]
A, B = uuid.uuid4(), uuid.uuid4()
RUN_A, RUN_B = uuid.uuid4(), uuid.uuid4()


def _dsn(base: str, **kw) -> str:
    return psycopg.conninfo.make_conninfo(base, **kw)


@pytest.fixture(scope="module")
def env():
    admin_dsn = os.environ["SPK03_ADMIN_DSN"]  # KeyError on purpose when absent
    pw = {r: secrets.token_urlsafe(24) for r in ROLES + ["rf_admin"]}
    db = "rf_spk03_" + uuid.uuid4().hex[:8]
    with psycopg.connect(admin_dsn, autocommit=True) as c:
        c.execute(sql.SQL("CREATE ROLE rf_admin LOGIN BYPASSRLS PASSWORD {}").format(sql.Literal(pw["rf_admin"])))
        for r in ROLES:
            c.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE PASSWORD {}")
                      .format(sql.Identifier(r), sql.Literal(pw[r])))
        c.execute(sql.SQL("CREATE DATABASE {} OWNER rf_admin").format(sql.Identifier(db)))
    dsn = {r: _dsn(admin_dsn, dbname=db, user=r, password=pw[r]) for r in pw}
    with psycopg.connect(dsn["rf_admin"], autocommit=True) as c:
        c.execute((HERE / "schema.sql").read_text(encoding="utf-8"))
        for t, tid in (("a", A), ("b", B)):
            c.execute("INSERT INTO tenants VALUES (%s, %s)", (tid, f"tenant-{t}"))
        for tid, rid in ((A, RUN_A), (B, RUN_B)):
            c.execute("INSERT INTO runs (tenant_id,id,goal,status,workflow_id) VALUES (%s,%s,%s,'QUEUED',%s)",
                      (tid, rid, f"CONFIDENTIAL goal of {tid}", f"rf-run-{tid}-{rid}"))
            aid = uuid.uuid4()
            c.execute("INSERT INTO action_proposals VALUES (%s,%s,%s,%s::jsonb)", (tid, aid, rid, '{"amount":"50000"}'))
            c.execute("INSERT INTO approvals (tenant_id,id,action_id,scope,status) VALUES (%s,%s,%s,'{}','PENDING')",
                      (tid, uuid.uuid4(), aid))
            c.execute("INSERT INTO activations (tenant_id,id,manifest,status) VALUES (%s,%s,'{}','ACTIVE')", (tid, uuid.uuid4()))
            c.execute("INSERT INTO commands (tenant_id,id,run_id,command_id,command_seq,command_type,state) "
                      "VALUES (%s,%s,%s,%s,1,'PAUSE','PERSISTED')", (tid, uuid.uuid4(), rid, uuid.uuid4()))
            c.execute("INSERT INTO outbox (tenant_id,id,run_id,kind,workflow_id,state) VALUES (%s,%s,%s,'SIGNAL_COMMAND',%s,'PENDING')",
                      (tid, uuid.uuid4(), rid, f"rf-run-{tid}-{rid}"))
            c.execute("INSERT INTO reconcile_queue (tenant_id,id,subject_type,subject_id,due_at) VALUES (%s,%s,'RUN_START',%s,now())",
                      (tid, uuid.uuid4(), rid))
            c.execute("INSERT INTO run_events VALUES (%s,%s,%s,1,'run.created')", (tid, uuid.uuid4(), rid))
            for split in ("TRAIN", "HOLDOUT"):
                c.execute("INSERT INTO eval_cases VALUES (%s,%s,%s,'{}')", (tid, uuid.uuid4(), split))
    yield dsn
    with psycopg.connect(admin_dsn, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(db)))
        for r in ROLES + ["rf_admin"]:
            c.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(r)))


def q(dsn, query, tenant=None, params=None):
    """One explicit transaction. The tenant is set transaction-local as the first statement (DATA-RLS-03)."""
    with psycopg.connect(dsn) as c:
        with c.transaction():
            if tenant:
                c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
            cur = c.execute(query, params)
            return cur.fetchall() if cur.description else []


# ---- A2-01: the relay cannot reach tenant business data ----
@pytest.mark.parametrize("table", ["runs", "approvals", "action_proposals", "activations",
                                   "resource_reservations", "run_events", "tenants"])
def test_relay_has_no_privilege_on_business_tables(env, table):
    with pytest.raises(errors.InsufficientPrivilege):
        q(env["rf_relay"], f"SELECT count(*) FROM {table}")
    with pytest.raises(errors.InsufficientPrivilege):
        q(env["rf_relay"], f"SELECT count(*) FROM {table}", tenant=A)


def test_relay_cannot_read_goal_or_arguments(env):
    with pytest.raises(errors.InsufficientPrivilege):
        q(env["rf_relay"], "SELECT goal FROM runs", tenant=A)
    with pytest.raises(errors.InsufficientPrivilege):
        q(env["rf_relay"], "SELECT arguments FROM action_proposals", tenant=A)


def test_relay_sees_outbox_across_tenants_but_only_granted_columns(env):
    rows = q(env["rf_relay"], "SELECT DISTINCT tenant_id FROM outbox")
    assert {r[0] for r in rows} == {A, B}
    with pytest.raises(errors.InsufficientPrivilege):
        q(env["rf_relay"], "SELECT created_at FROM outbox")


def test_relay_command_access_is_tenant_scoped_and_column_limited(env):
    assert q(env["rf_relay"], "SELECT count(*) FROM commands")[0][0] == 0  # tenant unset: zero rows
    rows = q(env["rf_relay"], "SELECT DISTINCT tenant_id FROM commands", tenant=A)
    assert {r[0] for r in rows} == {A}
    with pytest.raises(errors.InsufficientPrivilege):
        q(env["rf_relay"], "SELECT payload FROM commands", tenant=A)


def test_relay_status_view_exposes_ids_and_state_only(env):
    rows = q(env["rf_relay"], "SELECT tenant_id, run_id, command_id, state FROM relay_command_status")
    assert {r[0] for r in rows} == {A, B}
    with pytest.raises(errors.UndefinedColumn):
        q(env["rf_relay"], "SELECT payload FROM relay_command_status")


def test_relay_can_only_move_command_persisted_to_delivered(env):
    with pytest.raises(errors.InsufficientPrivilege):
        q(env["rf_relay"], "UPDATE commands SET state = 'APPLIED' WHERE true", tenant=A)
    q(env["rf_relay"], "UPDATE commands SET state = 'DELIVERED', delivered_at = now() WHERE true", tenant=A)
    assert q(env["rf_admin"], "SELECT state FROM commands WHERE tenant_id = %s", params=(A,))[0][0] == "DELIVERED"
    with pytest.raises((errors.CheckViolation, errors.InsufficientPrivilege)):
        q(env["rf_relay"], "UPDATE commands SET state = 'PERSISTED' WHERE true", tenant=A)


def test_relay_cannot_change_tenant_of_an_outbox_row(env):
    with pytest.raises(errors.InsufficientPrivilege):
        q(env["rf_relay"], "UPDATE outbox SET tenant_id = %s", params=(B,))


# ---- DATA-RLS-04: exactly two cross-tenant policies ----
def test_exactly_two_using_true_policies(env):
    rows = q(env["rf_admin"], "SELECT tablename, roles::text FROM pg_policies "
                              "WHERE schemaname = 'public' AND qual = 'true' ORDER BY tablename")
    assert [(r[0]) for r in rows] == ["outbox", "outbox", "reconcile_queue"]  # outbox has a SELECT and an UPDATE policy


# ---- DATA-RLS-01/02/09 for the service roles ----
TENANT_TABLES = ["runs", "action_proposals", "approvals", "activations", "resource_reservations",
                 "commands", "outbox", "reconcile_queue", "run_events", "eval_cases"]


def test_every_tenant_table_has_forced_rls_and_a_policy(env):
    rows = q(env["rf_admin"], "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, "
                              "(SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) "
                              "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                              "WHERE n.nspname = 'public' AND c.relkind = 'r'")
    bad = [r[0] for r in rows if not (r[1] and r[2] and r[3] >= 1)]
    assert bad == []


def test_service_roles_have_no_bypass_and_own_nothing(env):
    rows = q(env["rf_admin"], "SELECT rolname, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole FROM pg_roles "
                              "WHERE rolname = ANY(%s)", params=(ROLES,))
    assert len(rows) == 4 and not any(r[1] or r[2] or r[3] or r[4] for r in rows)
    owned = q(env["rf_admin"], "SELECT count(*) FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner "
                               "WHERE r.rolname = ANY(%s)", params=(ROLES,))
    assert owned[0][0] == 0


@pytest.mark.parametrize("role", ["rf_api", "rf_worker"])
@pytest.mark.parametrize("table", ["runs", "action_proposals", "approvals", "activations", "commands", "run_events"])
def test_tenant_a_cannot_read_tenant_b(env, role, table):
    with psycopg.connect(env[role]) as c:
        with c.transaction():
            c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(A),))
            try:
                rows = c.execute(f"SELECT DISTINCT tenant_id FROM {table}").fetchall()
            except errors.InsufficientPrivilege:
                pytest.skip(f"{role} has no SELECT on {table} by design")  # reported as skipped, never as passed
    assert {r[0] for r in rows} <= {A}


@pytest.mark.parametrize("role", ["rf_api", "rf_worker"])
def test_unset_tenant_returns_zero_rows(env, role):
    assert q(env[role], "SELECT count(*) FROM runs")[0][0] == 0


def test_guessed_id_returns_no_row(env):
    assert q(env["rf_worker"], "SELECT id FROM runs WHERE id = %s", tenant=A, params=(RUN_B,)) == []


def test_cross_tenant_insert_is_rejected(env):
    with pytest.raises(errors.InsufficientPrivilege):  # RLS WITH CHECK
        q(env["rf_api"], "INSERT INTO runs (tenant_id,id,goal,status,workflow_id) VALUES (%s,%s,'x','QUEUED','w')",
          tenant=A, params=(B, uuid.uuid4()))


def test_cross_tenant_foreign_key_is_rejected(env):
    with pytest.raises(errors.ForeignKeyViolation):
        b_action = q(env["rf_admin"], "SELECT id FROM action_proposals WHERE tenant_id = %s", params=(B,))[0][0]
        q(env["rf_worker"], "INSERT INTO approvals (tenant_id,id,action_id,scope,status) VALUES (%s,%s,%s,'{}','PENDING')",
          tenant=A, params=(A, uuid.uuid4(), b_action))


# ---- DATA-RLS-03: pooled connections do not carry the tenant ----
def test_pooled_connection_does_not_retain_tenant_after_commit(env):
    with ConnectionPool(env["rf_worker"], min_size=1, max_size=1, open=True) as pool:
        with pool.connection() as c:
            with c.transaction():
                c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(A),))
                assert c.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
        with pool.connection() as c:  # the same physical connection
            assert c.execute("SELECT current_setting('app.tenant_id', true)").fetchone()[0] in ("", None)
            assert c.execute("SELECT count(*) FROM runs").fetchone()[0] == 0


def test_autocommit_discards_tenant_setting_silently_so_repositories_must_use_transactions(env):
    """A2-33: in autocommit, is_local=true ends with the statement. The repository layer must refuse autocommit."""
    with psycopg.connect(env["rf_worker"], autocommit=True) as c:
        c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(A),))
        assert c.execute("SELECT count(*) FROM runs").fetchone()[0] == 0  # fails closed: zero rows, not another tenant's rows


# ---- DATA-RLS-07: holdout isolation by role, not by setting ----
def test_holdout_hidden_from_run_roles_even_if_setting_is_changed(env):
    with psycopg.connect(env["rf_worker"]) as c:
        with c.transaction():
            c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(A),))
            c.execute("SELECT set_config('app.holdout_access', 'on', true)")
            assert c.execute("SELECT count(*) FROM eval_cases WHERE split = 'HOLDOUT'").fetchone()[0] == 0
    assert q(env["rf_grader"], "SELECT count(*) FROM eval_cases WHERE split = 'HOLDOUT'", tenant=A)[0][0] == 1


def test_service_roles_cannot_delete_or_truncate(env):
    for role in ("rf_api", "rf_worker", "rf_relay", "rf_grader"):
        with pytest.raises(errors.InsufficientPrivilege):
            q(env[role], "DELETE FROM runs", tenant=A)
        with pytest.raises(errors.InsufficientPrivilege):
            q(env[role], "TRUNCATE runs")
