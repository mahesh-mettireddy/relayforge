"""T06 oracle (6): database-level cross-tenant isolation as each service role on the production migrations.

DATA-RLS-02, DATA-RLS-03, DATA-RLS-05, DATA-RLS-07, DATA-RLS-09, DATA-GEN-05, DATA-GEN-08.
The (role, table) pairs come from the grant manifest in expectations.py, so every readable table of every
role is exercised and nothing is skipped by design.
"""
import threading
import uuid

import psycopg
import pytest
from dbutil import execute, q
from expectations import SERVICE_ROLES, TENANT_TABLES, expected_grants
from psycopg import errors
from psycopg_pool import ConnectionPool

from relayforge.infrastructure.db.tenant_context import (
    TenantContextError,
    assert_clean_checkout,
    identity_transaction,
    tenant_transaction,
)

# Tables a role may read together with the column that carries the tenant.
CROSS_TENANT_READS = {("rf_relay", "outbox"), ("rf_worker", "reconcile_queue"), ("rf_relay", "relay_command_status")}


def _readable_pairs():
    pairs = []
    for (role, table), spec in sorted(expected_grants().items()):
        if table in ("alembic_version", "security_audit_events", "recovery_mode"):  # no tenant data, no RLS
            continue
        sel = spec["S"]
        col = "id" if table == "tenants" else "tenant_id"
        if sel == "ALL" or (isinstance(sel, list) and col in sel):
            pairs.append((role, table, col))
    return pairs


READABLE = _readable_pairs()
IDS = [f"{r}:{t}" for r, t, _ in READABLE]
# The documented cross-tenant discovery tables are covered by test_relay_isolation and the dedicated tests below.
SCOPED = [p for p in READABLE if (p[0], p[1]) not in CROSS_TENANT_READS]
SCOPED_IDS = [f"{r}:{t}" for r, t, _ in SCOPED]


def test_the_sweep_covers_every_tenant_table_through_at_least_one_role():
    covered = {t for _, t, _ in READABLE}
    assert covered >= set(TENANT_TABLES) - {"retention_jobs"}  # retention_jobs is readable by no service role


@pytest.mark.parametrize(("role", "table", "col"), SCOPED, ids=SCOPED_IDS)
def test_each_tenant_sees_only_its_own_rows(env, role, table, col):
    for mine, other in ((env.A.tenant, env.B.tenant), (env.B.tenant, env.A.tenant)):
        rows = q(env.dsn[role], f"SELECT DISTINCT {col} FROM {table}", tenant=mine)
        got = {r[0] for r in rows}
        assert other not in got
        assert got <= {mine}
    # not vacuous: tenant A really has rows in the table, visible to a role that may read it
    # (eval_cases and activations of tenant A are visible to every reader)
    assert q(env.dsn[role], f"SELECT count(*) FROM {table}", tenant=env.A.tenant)[0][0] >= 1


@pytest.mark.parametrize(("role", "table", "col"), READABLE, ids=IDS)
def test_unset_tenant_setting_returns_zero_rows(env, role, table, col):
    rows = q(env.dsn[role], f"SELECT count(*) FROM {table}")
    if (role, table) in CROSS_TENANT_READS:
        assert rows[0][0] >= 2  # the documented cross-tenant discovery policies, ids and state only
    else:
        assert rows[0][0] == 0


def test_cross_tenant_discovery_exists_only_where_documented(env):
    leaking = [(r, t) for r, t, _ in READABLE if q(env.dsn[r], f"SELECT count(*) FROM {t}")[0][0] > 0]
    assert sorted(leaking) == sorted(CROSS_TENANT_READS)


@pytest.mark.parametrize("role", ["rf_api", "rf_worker"])
@pytest.mark.parametrize("table", ["runs", "action_proposals", "approvals", "activations", "commands", "run_events",
                                   "artifacts", "audit_events", "entities"])
def test_guessed_id_of_another_tenant_returns_no_row(env, role, table):
    if table == "run_events":
        other_id = q(env.dsn["rf_admin"], "SELECT event_id FROM run_events WHERE tenant_id = %s", params=(env.B.tenant,))[0][0]
        rows = q(env.dsn[role], "SELECT event_id FROM run_events WHERE event_id = %s", tenant=env.A.tenant, params=(other_id,))
    else:
        other_id = q(env.dsn["rf_admin"], f"SELECT id FROM {table} WHERE tenant_id = %s", params=(env.B.tenant,))[0][0]
        rows = q(env.dsn[role], f"SELECT id FROM {table} WHERE id = %s", tenant=env.A.tenant, params=(other_id,))
    assert rows == []


def _updatable_pairs():
    pairs = []
    for (role, table), spec in sorted(expected_grants().items()):
        if role in ("rf_api", "rf_worker", "rf_grader") and spec["U"] and table not in ("alembic_version",):
            col = spec["U"][0] if isinstance(spec["U"], list) else None
            if col:
                pairs.append((role, table, col))
    return pairs


@pytest.mark.parametrize(("role", "table", "col"), _updatable_pairs(), ids=lambda v: str(v))
def test_update_of_another_tenants_rows_touches_nothing(env, role, table, col):
    key = "id" if table == "tenants" else "tenant_id"
    stmt = f"UPDATE {table} SET {col} = {col} WHERE {key} = %s"
    assert execute(env.dsn[role], stmt, tenant=env.A.tenant, params=(env.B.tenant,)) == 0
    assert execute(env.dsn[role], stmt, tenant=env.B.tenant, params=(env.B.tenant,)) >= 1  # the same statement works in-tenant


INSERTABLE = [(r, t) for (r, t), s in sorted(expected_grants().items())
              if s["I"] and t in TENANT_TABLES and t != "tenants"]


@pytest.mark.parametrize(("role", "table"), INSERTABLE, ids=lambda v: str(v))
def test_insert_for_another_tenant_is_rejected_by_with_check(env, role, table):
    # RLS WITH CHECK is evaluated before column constraints, so a bare tenant_id insert is enough.
    stmt, params = f"INSERT INTO {table} (tenant_id) VALUES (%s)", (env.B.tenant,)
    if table == "action_intents":
        # The BEFORE INSERT hash guard looks the proposal up under the caller's policy, finds none and rejects first.
        expected: type[Exception] = errors.CheckViolation
        match = ""
    else:
        expected, match = errors.InsufficientPrivilege, "row-level security"
    with pytest.raises(expected, match=match):
        q(env.dsn[role], stmt, tenant=env.A.tenant, params=params)
    with pytest.raises(expected, match=match):
        q(env.dsn[role], stmt, params=params)  # no tenant set at all


def test_insert_with_unset_tenant_is_rejected_for_the_run_table(env):
    with pytest.raises(errors.InsufficientPrivilege):
        q(env.dsn["rf_api"], "INSERT INTO runs (tenant_id, id, goal, status, workflow_id) VALUES (%s, %s, 'x', 'QUEUED', 'w')",
          params=(env.A.tenant, uuid.uuid4()))


def test_cross_tenant_foreign_key_is_rejected_even_with_a_guessed_id(env):
    b_action = env.B.action
    with pytest.raises(errors.ForeignKeyViolation):
        q(env.dsn["rf_worker"],
          "INSERT INTO approvals (tenant_id, id, action_id, run_id, status, action_hash, hash_version, bound_resources, "
          "dependency_vector, dependency_vector_hash, revocation_epoch, maker_principal_id, scope, expires_at) "
          "VALUES (%s, %s, %s, %s, 'PENDING', %s, 1, '[]', '{}', %s, 1, %s, '{}', now() + interval '1 hour')",
          tenant=env.A.tenant,
          params=(env.A.tenant, uuid.uuid4(), b_action, env.A.run, b"\x01" * 32, b"\x02" * 32, env.A.maker))


@pytest.mark.parametrize("role", SERVICE_ROLES)
@pytest.mark.parametrize("table", sorted(TENANT_TABLES))
def test_service_roles_cannot_delete_or_truncate(env, role, table):
    with pytest.raises(errors.InsufficientPrivilege):
        q(env.dsn[role], f"DELETE FROM {table}", tenant=env.A.tenant)
    with pytest.raises(errors.InsufficientPrivilege):
        q(env.dsn[role], f"TRUNCATE {table}")


def test_malformed_tenant_setting_fails_closed_with_an_error(env):
    with pytest.raises(errors.InvalidTextRepresentation):
        q(env.dsn["rf_worker"], "SELECT count(*) FROM runs", tenant="not-a-uuid")  # type: ignore[arg-type]


def test_tenant_id_in_a_body_is_not_trusted_the_setting_wins(env):
    # An insert that names the other tenant while the context is A is refused (DATA-GEN-08).
    with pytest.raises(errors.InsufficientPrivilege):
        q(env.dsn["rf_api"], "INSERT INTO idempotency_keys (tenant_id, id, principal_id, operation, key, request_hash, state, "
                             "expires_at) VALUES (%s, %s, %s, 'op', 'key-00000001', %s, 'COMPLETED', now())",
          tenant=env.A.tenant, params=(env.B.tenant, uuid.uuid4(), env.B.maker, b"\x00" * 32))


# ---- DATA-RLS-05: identity lookup before the tenant is known ----
def _identity(dsn, issuer, subject, query):
    with psycopg.connect(dsn) as c, c.transaction():
        c.execute("SELECT set_config('app.issuer', %s, true), set_config('app.subject', %s, true)", (issuer, subject))
        return c.execute(query).fetchall()


def test_identity_lookup_returns_only_the_callers_own_rows(env):
    for tenant, sub in ((env.A, "a-maker"), (env.B, "b-maker")):
        assert [r[0] for r in _identity(env.dsn["rf_api"], "https://idp.test", sub, "SELECT tenant_id FROM principals")] == [tenant.tenant]
        assert [r[0] for r in _identity(env.dsn["rf_api"], "https://idp.test", sub, "SELECT tenant_id FROM memberships")] == [tenant.tenant]
        assert [r[0] for r in _identity(env.dsn["rf_api"], "https://idp.test", sub, "SELECT id FROM tenants")] == [tenant.tenant]


def test_identity_lookup_fails_closed(env):
    assert _identity(env.dsn["rf_api"], "https://idp.test", "nobody", "SELECT count(*) FROM principals")[0][0] == 0
    assert _identity(env.dsn["rf_api"], "https://other-idp", "a-maker", "SELECT count(*) FROM principals")[0][0] == 0
    assert q(env.dsn["rf_api"], "SELECT count(*) FROM principals")[0][0] == 0
    assert q(env.dsn["rf_api"], "SELECT count(*) FROM tenants")[0][0] == 0


def test_identity_lookup_policies_exist_for_rf_api_only(env):
    rows = q(env.dsn["rf_admin"], "SELECT tablename, roles::text, cmd FROM pg_policies WHERE policyname = 'identity_lookup' "
                                  "ORDER BY tablename")
    assert rows == [("memberships", "{rf_api}", "SELECT"), ("principals", "{rf_api}", "SELECT"), ("tenants", "{rf_api}", "SELECT")]
    assert _identity(env.dsn["rf_worker"], "https://idp.test", "a-maker", "SELECT count(*) FROM tenants") == [(0,)]
    for role in ("rf_grader", "rf_relay"):  # no SELECT on tenants at all
        with pytest.raises(errors.InsufficientPrivilege):
            _identity(env.dsn[role], "https://idp.test", "a-maker", "SELECT count(*) FROM tenants")


# ---- DATA-RLS-07: holdout isolation by role, not by setting ----
def test_holdout_hidden_from_run_roles_even_if_a_setting_is_changed(env):
    for role in ("rf_worker", "rf_api"):
        with psycopg.connect(env.dsn[role]) as c, c.transaction():
            c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(env.A.tenant),))
            c.execute("SELECT set_config('app.holdout_access', 'on', true)")
            assert c.execute("SELECT count(*) FROM eval_cases WHERE split = 'HOLDOUT'").fetchone() == (0,)
            assert c.execute("SELECT count(*) FROM eval_cases WHERE split = 'TRAIN_DEV'").fetchone() == (1,)
    assert q(env.dsn["rf_grader"], "SELECT count(*) FROM eval_cases WHERE split = 'HOLDOUT'", tenant=env.A.tenant) == [(1,)]
    assert q(env.dsn["rf_grader"], "SELECT count(*) FROM eval_cases WHERE split = 'HOLDOUT'", tenant=env.B.tenant) == [(1,)]
    # holdout content never reaches a run role, not even by a guessed id
    assert q(env.dsn["rf_worker"], "SELECT expected FROM eval_cases WHERE id = %s", tenant=env.A.tenant,
             params=(env.A.case_holdout,)) == []


def test_grader_reads_holdout_only_inside_its_tenant(env):
    ids = {r[0] for r in q(env.dsn["rf_grader"], "SELECT id FROM eval_cases", tenant=env.A.tenant)}
    assert ids == {env.A.case_train, env.A.case_holdout}


# ---- DATA-RLS-03: pooled connections do not carry the tenant ----
def test_pooled_connection_does_not_retain_tenant_after_commit(env):
    expected = q(env.dsn["rf_admin"], "SELECT count(*) FROM runs WHERE tenant_id = %s", params=(env.A.tenant,))[0][0]
    assert expected >= 1
    with ConnectionPool(env.dsn["rf_worker"], min_size=1, max_size=1, open=True) as pool:
        with pool.connection() as c:
            with c.transaction():
                c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(env.A.tenant),))
                assert c.execute("SELECT count(*) FROM runs").fetchone() == (expected,)
        with pool.connection() as c:  # the same physical connection
            assert c.execute("SELECT current_setting('app.tenant_id', true)").fetchone()[0] in ("", None)
            assert c.execute("SELECT count(*) FROM runs").fetchone() == (0,)
            assert_clean_checkout(c)


def test_pooled_connection_does_not_retain_tenant_after_rollback(env):
    with ConnectionPool(env.dsn["rf_worker"], min_size=1, max_size=1, open=True) as pool:
        with pool.connection() as c:
            try:
                with c.transaction():
                    c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(env.A.tenant),))
                    raise RuntimeError("force rollback")
            except RuntimeError:
                pass
        with pool.connection() as c:
            assert c.execute("SELECT count(*) FROM runs").fetchone() == (0,)
            assert_clean_checkout(c)


def test_tenant_context_does_not_leak_between_concurrent_borrowers(env):
    seen: dict[str, set[uuid.UUID]] = {}
    errors_seen: list[BaseException] = []
    with ConnectionPool(env.dsn["rf_worker"], min_size=2, max_size=4, open=True) as pool:

        def work(name: str, tenant: uuid.UUID) -> None:
            try:
                got: set[uuid.UUID] = set()
                for _ in range(30):
                    with pool.connection() as c:
                        assert_clean_checkout(c)
                        with tenant_transaction(c, tenant):
                            got |= {r[0] for r in c.execute("SELECT DISTINCT tenant_id FROM runs").fetchall()}
                seen[name] = got
            except BaseException as exc:  # noqa: BLE001 - reported below
                errors_seen.append(exc)

        threads = [threading.Thread(target=work, args=("a", env.A.tenant)), threading.Thread(target=work, args=("b", env.B.tenant))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    assert errors_seen == []
    assert seen == {"a": {env.A.tenant}, "b": {env.B.tenant}}


def test_autocommit_discards_the_setting_so_repositories_must_refuse_it(env):
    """A2-33: with is_local = true and autocommit the setting ends with the statement. Zero rows, never another tenant's rows."""
    with psycopg.connect(env.dsn["rf_worker"], autocommit=True) as c:
        c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(env.A.tenant),))
        assert c.execute("SELECT count(*) FROM runs").fetchone() == (0,)
        with pytest.raises(TenantContextError):
            with tenant_transaction(c, env.A.tenant):
                pass
        with pytest.raises(TenantContextError):
            with identity_transaction(c, "https://idp.test", "a-maker"):
                pass


def test_tenant_transaction_helper_scopes_reads_and_resets(env):
    with psycopg.connect(env.dsn["rf_worker"]) as c:
        with tenant_transaction(c, env.A.tenant):
            assert {r[0] for r in c.execute("SELECT DISTINCT tenant_id FROM runs").fetchall()} == {env.A.tenant}
        assert_clean_checkout(c)
        assert c.execute("SELECT count(*) FROM runs").fetchone() == (0,)


def test_checkout_hook_detects_a_leftover_session_level_tenant(env):
    with psycopg.connect(env.dsn["rf_worker"], autocommit=True) as c:
        c.execute("SELECT set_config('app.tenant_id', %s, false)", (str(env.A.tenant),))  # what the code must never do
        with pytest.raises(TenantContextError):
            assert_clean_checkout(c)
