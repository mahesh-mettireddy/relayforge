"""T06 catalog tests on the production migrations: tables and tiers, FORCE RLS, roles, grant manifest.

DATA-GEN-13 (table tier catalog), DATA-RLS-01, DATA-RLS-04, DATA-RLS-08, DATA-ROL-01, DATA-ROL-02, DATA-ROL-04.
Expectations come from tests/security/expectations.py (written from DATA_MODEL.md), not from the migrations.
"""
import pytest
from dbutil import q
from expectations import (
    RECOVERY_RLS_TABLES,
    SCOPE_ID_TABLES,
    SERVICE_ROLES,
    TABLE_TIERS,
    TABLES_WITHOUT_RLS,
    TENANT_TABLES,
    expected_grants,
)


def _admin(env, query, params=None):
    return env.admin.execute(query, params).fetchall()


def _columns(env, table):
    rows = _admin(
        env,
        """
        SELECT c.column_name,
               (c.is_generated = 'ALWAYS' OR c.is_identity = 'YES') AS generated,
               EXISTS (SELECT 1 FROM information_schema.key_column_usage k
                       JOIN information_schema.table_constraints tc
                         ON tc.constraint_name = k.constraint_name AND tc.table_schema = k.table_schema
                       WHERE tc.constraint_type = 'PRIMARY KEY' AND k.table_schema = 'public'
                         AND k.table_name = c.table_name AND k.column_name = c.column_name) AS pk
        FROM information_schema.columns c WHERE c.table_schema = 'public' AND c.table_name = %s
        ORDER BY c.ordinal_position
        """,
        (table,),
    )
    return [{"name": r[0], "generated": r[1], "pk": r[2]} for r in rows]


def _expand(spec, columns):
    names = [c["name"] for c in columns]
    if spec is None:
        return set()
    if spec == "ALL":
        return set(names)
    if spec == "MUTABLE":
        return {c["name"] for c in columns if not (c["pk"] or c["generated"] or c["name"] == "created_at")}
    if isinstance(spec, tuple) and spec[0] == "EXCEPT":
        return {c["name"] for c in columns if c["name"] not in spec[1] and not c["generated"]}
    assert set(spec) <= set(names), f"manifest names an unknown column: {set(spec) - set(names)}"
    return set(spec)


# ---- DATA-GEN-13: table catalog with tiers ----
def test_every_table_is_in_the_tier_catalog_and_nothing_else(env):
    rows = _admin(env, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    actual = {r[0] for r in rows}
    assert actual - {"alembic_version"} == set(TABLE_TIERS)
    assert len(TABLE_TIERS) == 63  # DATA-T01..T60, budget_reservations (T61), recovery_mode and its events (revision 0004)
    assert all(t in {"L1", "L2", "L3", "P1", "P2"} for t in TABLE_TIERS.values())


# ---- DATA-RLS-01 ----
def test_every_table_with_tenant_id_has_enabled_forced_rls_and_a_policy(env):
    rows = _admin(
        env,
        "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, "
        "(SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind = 'r'",
    )
    by_name = {r[0]: r for r in rows}
    bad = [t for t, r in by_name.items() if t not in TABLES_WITHOUT_RLS and not (r[1] and r[2] and r[3] >= 1)]
    assert bad == []
    assert sorted(t for t in by_name if t not in TABLES_WITHOUT_RLS) == sorted([*TENANT_TABLES, *RECOVERY_RLS_TABLES])
    # the only tables without RLS hold no tenant data (DATA-RLS-01)
    for t in TABLES_WITHOUT_RLS & set(by_name):
        assert not by_name[t][1] and by_name[t][3] == 0


def test_tenant_id_column_exists_exactly_on_the_rls_tables(env):
    rows = _admin(env, "SELECT c.table_name FROM information_schema.columns c JOIN pg_tables t "
                       "ON t.schemaname = c.table_schema AND t.tablename = c.table_name "
                       "WHERE c.table_schema = 'public' AND c.column_name = 'tenant_id'")
    assert {r[0] for r in rows} == (set(TENANT_TABLES) - {"tenants"}) | SCOPE_ID_TABLES | RECOVERY_RLS_TABLES


def test_rf_current_tenant_helper_is_stable_sql_and_fails_closed(env):
    row = _admin(env, "SELECT provolatile, prosecdef, prosrc FROM pg_proc WHERE proname = 'rf_current_tenant'")[0]
    assert row[0] == "s" and row[1] is False
    assert "app.tenant_id" in row[2]
    assert q(env.dsn["rf_api"], "SELECT rf_current_tenant()")[0][0] is None
    assert q(env.dsn["rf_api"], "SELECT rf_current_tenant()", tenant=env.A.tenant)[0][0] == env.A.tenant


# ---- DATA-RLS-04: exactly two tables carry a USING (true) policy ----
def test_exactly_two_cross_tenant_policy_tables_one_per_role(env):
    rows = _admin(env, "SELECT tablename, policyname, cmd, roles::text FROM pg_policies "
                       "WHERE schemaname = 'public' AND qual = 'true' ORDER BY tablename, policyname")
    assert {r[0] for r in rows} == {"outbox", "reconcile_queue"}
    assert sorted((r[0], r[2], r[3]) for r in rows) == [
        ("outbox", "SELECT", "{rf_relay}"),
        ("outbox", "UPDATE", "{rf_relay}"),
        ("reconcile_queue", "SELECT", "{rf_worker}"),
    ]


def test_standard_policy_expression_on_every_tenant_table(env):
    rows = _admin(env, "SELECT tablename, qual, with_check, roles::text FROM pg_policies "
                       "WHERE schemaname = 'public' AND policyname = 'tenant_isolation'")
    by = {r[0]: r for r in rows}
    assert set(by) == set(TENANT_TABLES) - {"audit_events"}
    for table, (_, qual, check, roles) in by.items():
        col = "id" if table == "tenants" else "tenant_id"
        assert qual == f"({col} = rf_current_tenant())", table
        assert check == f"({col} = rf_current_tenant())", table
        assert set(roles.strip("{}").split(",")) == set(SERVICE_ROLES), table


# ---- DATA-RLS-06 / DATA-AUD-01: audit_events has no UPDATE or DELETE policy ----
def test_audit_events_has_only_insert_and_select_policies(env):
    rows = _admin(env, "SELECT cmd, roles::text FROM pg_policies WHERE tablename = 'audit_events' ORDER BY cmd")
    assert rows == [("INSERT", "{rf_api,rf_worker}"), ("SELECT", "{rf_api,rf_worker}")]


# ---- DATA-RLS-08: no bypass paths ----
def test_no_security_definer_function_and_only_one_security_barrier_view(env):
    assert _admin(env, "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
                       "WHERE n.nspname = 'public' AND p.prosecdef")[0][0] == 0
    views = _admin(env, "SELECT c.relname, c.reloptions::text, r.rolname FROM pg_class c "
                        "JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_roles r ON r.oid = c.relowner "
                        "WHERE n.nspname = 'public' AND c.relkind = 'v'")
    assert len(views) == 1
    name, options, owner = views[0]
    assert name == "relay_command_status" and "security_barrier=true" in options and owner == "rf_admin"
    cols = _admin(env, "SELECT column_name FROM information_schema.columns WHERE table_name = 'relay_command_status' "
                       "ORDER BY ordinal_position")
    assert [c[0] for c in cols] == ["tenant_id", "run_id", "command_id", "state"]


# ---- DATA-ROL-01 ----
def test_service_roles_have_no_privileges_flags_and_own_nothing(env):
    rows = _admin(env, "SELECT rolname, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole, rolcanlogin FROM pg_roles "
                       "WHERE rolname = ANY(%s)", (list(SERVICE_ROLES),))
    assert len(rows) == 4
    assert not any(r[1] or r[2] or r[3] or r[4] for r in rows)
    assert all(r[5] for r in rows)
    owned = _admin(env, "SELECT count(*) FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner WHERE r.rolname = ANY(%s)",
                   (list(SERVICE_ROLES),))
    assert owned[0][0] == 0
    funcs = _admin(env, "SELECT count(*) FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner WHERE r.rolname = ANY(%s)",
                   (list(SERVICE_ROLES),))
    assert funcs[0][0] == 0


def test_rf_admin_owns_every_application_object_and_bypasses_rls(env):
    rows = _admin(env, "SELECT DISTINCT r.rolname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                       "JOIN pg_roles r ON r.oid = c.relowner WHERE n.nspname = 'public' AND c.relkind IN ('r','v','S','i')")
    assert [r[0] for r in rows] == ["rf_admin"]
    assert _admin(env, "SELECT rolbypassrls, rolsuper FROM pg_roles WHERE rolname = 'rf_admin'")[0] == (True, False)


def test_rf_backup_is_read_only_when_present(env):
    row = _admin(env, "SELECT rolbypassrls FROM pg_roles WHERE rolname = 'rf_backup'")
    assert row == [(True,)]  # created by the test bootstrap, as a deployment bootstrap would
    tables = [r[0] for r in _admin(env, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'")]
    for table in tables:
        assert _admin(env, "SELECT has_table_privilege('rf_backup', %s, 'SELECT')", (table,))[0][0] is True
        for priv in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
            assert _admin(env, "SELECT has_table_privilege('rf_backup', %s, %s)", (table, priv))[0][0] is False


# ---- DATA-ROL-02 ----
@pytest.mark.parametrize("role", SERVICE_ROLES)
def test_no_service_role_has_delete_truncate_references_or_trigger(env, role):
    tables = [r[0] for r in _admin(env, "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                                        "WHERE n.nspname = 'public' AND c.relkind IN ('r','v')")]
    bad = []
    for table in tables:
        for priv in ("DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"):
            if _admin(env, "SELECT has_table_privilege(%s, %s, %s)", (role, table, priv))[0][0]:
                bad.append((table, priv))
    assert bad == []


def test_public_has_no_privilege_on_tables_functions_or_schema_create(env):
    assert _admin(env, "SELECT count(*) FROM information_schema.role_table_grants "
                       "WHERE grantee = 'PUBLIC' AND table_schema = 'public'")[0][0] == 0
    for role in SERVICE_ROLES:
        assert _admin(env, "SELECT has_schema_privilege(%s, 'public', 'CREATE')", (role,))[0][0] is False
        assert _admin(env, "SELECT has_schema_privilege(%s, 'public', 'USAGE')", (role,))[0][0] is True
    funcs = [r[0] for r in _admin(env, "SELECT p.oid::regprocedure::text FROM pg_proc p JOIN pg_namespace n "
                                       "ON n.oid = p.pronamespace WHERE n.nspname = 'public'")]
    for fn in funcs:
        for role in SERVICE_ROLES:
            allowed = fn == "rf_current_tenant()"
            assert _admin(env, "SELECT has_function_privilege(%s, %s::regprocedure, 'EXECUTE')", (role, fn))[0][0] == allowed, (role, fn)


# ---- DATA-ROL-04: grant manifest ----
def _relations(env):
    rows = _admin(env, "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                       "WHERE n.nspname = 'public' AND c.relkind IN ('r','v')")
    return sorted(r[0] for r in rows)


def test_grant_matrix_matches_the_manifest_exactly(env):
    manifest = expected_grants()
    relations = _relations(env)
    unknown = {t for (_, t) in manifest} - set(relations)
    assert unknown == set(), f"manifest names relations that do not exist: {unknown}"
    all_columns = {t: _columns(env, t) for t in relations}
    drift: list[str] = []
    for role in SERVICE_ROLES:
        got = {}
        for priv in ("SELECT", "UPDATE"):
            rows = _admin(
                env,
                "SELECT c.table_name, c.column_name FROM information_schema.columns c "
                "WHERE c.table_schema = 'public' AND has_column_privilege(%s, format('%%I.%%I', c.table_schema, c.table_name), "
                "c.column_name, %s)",
                (role, priv),
            )
            got[priv] = {}
            for table, column in rows:
                got[priv].setdefault(table, set()).add(column)
        inserts = {r[0] for r in _admin(
            env, "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                 "WHERE n.nspname = 'public' AND c.relkind IN ('r','v') AND has_table_privilege(%s, c.oid, 'INSERT')", (role,))}
        for table in relations:
            want = manifest.get((role, table), {"S": None, "I": False, "U": None})
            want_s, want_u = _expand(want["S"], all_columns[table]), _expand(want["U"], all_columns[table])
            got_s, got_u = got["SELECT"].get(table, set()), got["UPDATE"].get(table, set())
            if got_s != want_s:
                drift.append(f"{role} SELECT {table}: extra {sorted(got_s - want_s)} missing {sorted(want_s - got_s)}")
            if got_u != want_u:
                drift.append(f"{role} UPDATE {table}: extra {sorted(got_u - want_u)} missing {sorted(want_u - got_u)}")
            if (table in inserts) != want["I"]:
                drift.append(f"{role} INSERT {table}: got {table in inserts} want {want['I']}")
    assert drift == []


def test_retention_jobs_and_security_audit_events_are_not_readable_by_service_roles(env):
    for role in SERVICE_ROLES:
        for table in ("retention_jobs", "security_audit_events"):
            assert _admin(env, "SELECT has_table_privilege(%s, %s, 'SELECT')", (role, table))[0][0] is False
        assert _admin(env, "SELECT has_table_privilege(%s, 'retention_jobs', 'INSERT')", (role,))[0][0] is False


def test_service_roles_can_read_the_schema_version_but_not_change_it(env):
    for role in SERVICE_ROLES:
        assert q(env.dsn[role], "SELECT version_num FROM alembic_version")[0][0] == "0004_hardening"
        assert _admin(env, "SELECT has_table_privilege(%s, 'alembic_version', 'UPDATE')", (role,))[0][0] is False


def test_no_service_role_has_sequence_privileges(env):
    for row in _admin(env, "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                           "WHERE n.nspname = 'public' AND c.relkind = 'S'"):
        for role in SERVICE_ROLES:
            for priv in ("USAGE", "SELECT", "UPDATE"):
                assert _admin(env, "SELECT has_sequence_privilege(%s, %s, %s)", (role, row[0], priv))[0][0] is False
