"""T06 on the production database path (ci-t06 workflow only).

The cluster is a postgres:16.6-bookworm container whose first start ran deploy/postgres/01-roles.sh with the
pg_* secret files, exactly as in deploy/compose/compose.yml. The migrations are the real Alembic revisions.
Environment (set by the workflow, values never printed):
  RF_T06_HOST, RF_T06_PORT, RF_T06_SECRETS_DIR (files pg_admin, pg_api, pg_worker, pg_relay, pg_grader, pg_backup),
  RF_T06_EVIDENCE_DIR (optional, receives t06-prod-pending.json).
PENDING items are never silent: each is asserted in its current state and listed in the evidence file.
"""
import json
import os
import pathlib
import subprocess
import sys
import uuid
from urllib.parse import quote

import psycopg
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[3]
BACKEND = ROOT / "backend"
HOST, PORT = os.environ["RF_T06_HOST"], os.environ["RF_T06_PORT"]
SECRETS = pathlib.Path(os.environ["RF_T06_SECRETS_DIR"])
RUNTIME = ("rf_api", "rf_worker", "rf_relay", "rf_grader")
FRESH_DB, UPGRADE_DB = "relayforge", "relayforge_upgrade"
HAS_0004 = any((BACKEND / "migrations" / "versions").glob("0004_*.py"))
PENDING: list[str] = []


def _pw(role: str) -> str:
    name = "pg_admin" if role == "rf_admin" else "pg_" + role.removeprefix("rf_")
    return (SECRETS / name).read_text(encoding="utf-8").strip()


def connect(role: str, db: str, tenant: uuid.UUID | None = None) -> psycopg.Connection:
    conn = psycopg.connect(host=HOST, port=PORT, user=role, password=_pw(role), dbname=db, autocommit=False)
    if tenant:
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant),))
    return conn


def q(role: str, db: str, sql: str, params=None, tenant: uuid.UUID | None = None) -> list[tuple]:
    with connect(role, db, tenant) as conn:
        cur = conn.execute(sql, params)
        rows = cur.fetchall() if cur.description else []
        conn.commit()
        return rows


def alembic(db: str, target: str) -> None:
    dsn = f"postgresql://rf_admin:{quote(_pw('rf_admin'), safe='')}@{HOST}:{PORT}/{db}"
    r = subprocess.run([sys.executable, "-m", "alembic", "-c", "alembic.ini", "upgrade", target], cwd=BACKEND,  # noqa: S603  # fixed argv
                       env={**os.environ, "RELAYFORGE_MIGRATE_DSN": dsn, "RELAYFORGE_BACKEND_DIR": str(BACKEND)},
                       capture_output=True, text=True, check=False)
    assert r.returncode == 0, f"alembic upgrade {target} on {db} failed:\n{r.stderr[-1500:].replace(_pw('rf_admin'), '***')}"


def head_revision() -> str:
    r = subprocess.run([sys.executable, "-m", "alembic", "-c", "alembic.ini", "heads"], cwd=BACKEND,  # noqa: S603  # fixed argv
                       capture_output=True, text=True, check=True)
    return r.stdout.split()[0]


def _seed_tenant(db: str, slug: str) -> uuid.UUID:
    t = uuid.uuid4()
    q("rf_admin", db, "INSERT INTO tenants (id, slug, display_name, status) VALUES (%s, %s, 'x', 'ACTIVE')", (t, slug))
    return t


@pytest.fixture(scope="session")
def dbs():
    """Fresh init at head, and an upgrade from the previous revision with data present."""
    q("rf_admin", "postgres", "SELECT 1")  # superuser from 01-roles.sh bootstrap can connect
    alembic(FRESH_DB, "head")
    with connect("rf_admin", "postgres") as c:
        c.autocommit = True
        c.execute(f"CREATE DATABASE {UPGRADE_DB} OWNER rf_admin")
        c.execute(f"REVOKE ALL ON DATABASE {UPGRADE_DB} FROM PUBLIC")
        c.execute(f"GRANT CONNECT ON DATABASE {UPGRADE_DB} TO rf_api, rf_worker, rf_relay, rf_grader, rf_backup")
    alembic(UPGRADE_DB, "0002_integrity")
    survivor = _seed_tenant(UPGRADE_DB, "survivor")
    alembic(UPGRADE_DB, "head")
    yield {"survivor": survivor}
    out = os.environ.get("RF_T06_EVIDENCE_DIR")
    if out:
        pathlib.Path(out).mkdir(parents=True, exist_ok=True)
        (pathlib.Path(out) / "t06-prod-pending.json").write_text(json.dumps({"pending": sorted(set(PENDING))}, indent=1) + "\n")


@pytest.fixture(params=[FRESH_DB, UPGRADE_DB])
def db(request, dbs):
    return request.param


def test_upgrade_keeps_data_and_reaches_head(dbs):
    assert q("rf_admin", UPGRADE_DB, "SELECT count(*) FROM tenants WHERE id = %s", (dbs["survivor"],)) == [(1,)]
    for name in (FRESH_DB, UPGRADE_DB):
        rev = q("rf_admin", name, "SELECT version_num FROM alembic_version")[0][0]
        assert rev.startswith(head_revision().split("_")[0])


def test_runtime_roles_are_not_privileged(dbs):
    rows = q("rf_admin", "postgres", "SELECT rolname, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolreplication "
             "FROM pg_roles WHERE rolname = ANY(%s)", (list(RUNTIME),))
    assert {r[0] for r in rows} == set(RUNTIME)
    for name, sup, byp, crole, cdb, repl in rows:
        assert not (sup or byp or crole or cdb or repl), name


def test_bypassrls_only_for_rf_backup_and_the_bootstrap_superuser(dbs):
    rows = q("rf_admin", "postgres", "SELECT rolname FROM pg_roles WHERE rolbypassrls AND NOT rolsuper")
    assert sorted(r[0] for r in rows) == ["rf_backup"]
    assert q("rf_admin", "postgres", "SELECT rolsuper FROM pg_roles WHERE rolname = 'rf_backup'") == [(False,)]
    sup = {r[0] for r in q("rf_admin", "postgres", "SELECT rolname FROM pg_roles WHERE rolsuper AND rolname NOT LIKE 'pg\\_%'")}
    assert sup == {"rf_admin"}


def test_runtime_roles_own_nothing(db):
    owned = q("rf_admin", db, "SELECT c.relname, r.rolname FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner "
              "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND r.rolname = ANY(%s)", (list(RUNTIME) + ["rf_backup"],))
    assert owned == []


def test_forced_rls_on_every_tenant_table(db):
    rows = q("rf_admin", db, "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity FROM pg_class c "
             "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind = 'r' "
             "AND (c.relname = 'tenants' OR EXISTS (SELECT 1 FROM information_schema.columns k WHERE k.table_schema = 'public' "
             "AND k.table_name = c.relname AND k.column_name = 'tenant_id'))")
    assert len(rows) > 20
    assert [r[0] for r in rows if r[0] not in RLS_EXEMPT and not (r[1] and r[2])] == []


# Approved by design, scoped to this one table: backend/migrations/sql/0004_hardening.sql creates recovery_mode_events
# without RLS ("rf_admin owns both tables", REVOKE ALL FROM PUBLIC, no service role holds a privilege) and
# tests/security/expectations.py lists it in TABLES_WITHOUT_RLS. It keeps a tenant_id scope column only.
# test_recovery_mode_events_is_owner_only below asserts the premise of the exemption.
RLS_EXEMPT = frozenset({"recovery_mode_events"})


@pytest.mark.skipif(not HAS_0004, reason="recovery_mode_events is created by migration 0004")
def test_recovery_mode_events_is_owner_only(db):
    assert q("rf_admin", db, "SELECT relname FROM pg_class WHERE relname = 'recovery_mode_events' AND relkind = 'r'") == [
        ("recovery_mode_events",)]
    assert q("rf_admin", db, "SELECT r.rolname FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner "
             "WHERE c.relname = 'recovery_mode_events'") == [("rf_admin",)]
    privs = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
    for role in RUNTIME:  # no service role holds any privilege, table level or column level
        for priv in privs:
            assert q("rf_admin", db, "SELECT has_table_privilege(%s, 'public.recovery_mode_events', %s)",
                     (role, priv)) == [(False,)], (role, priv)
        assert q("rf_admin", db, "SELECT has_any_column_privilege(%s, 'public.recovery_mode_events', "
                 "'SELECT,INSERT,UPDATE,REFERENCES')", (role,)) == [(False,)], role
    # rf_backup reads every public table through the default privileges of 0003 (a dump must be complete) and
    # holds nothing else, the same contract test_rf_backup_is_read_only_with_sequence_state_pending_on_pr35 asserts.
    for priv in privs:
        assert q("rf_admin", db, "SELECT has_table_privilege('rf_backup', 'public.recovery_mode_events', %s)",
                 (priv,)) == [(priv == "SELECT",)], priv
    # ACL entries other than the owner's, including PUBLIC (grantee 0): only rf_backup SELECT, no column ACLs.
    assert q("rf_admin", db, "SELECT coalesce(r.rolname, 'PUBLIC'), a.privilege_type FROM pg_class c, aclexplode(c.relacl) a "
             "LEFT JOIN pg_roles r ON r.oid = a.grantee WHERE c.relname = 'recovery_mode_events' AND a.grantee <> c.relowner "
             "ORDER BY 1, 2") == [("rf_backup", "SELECT")]
    assert q("rf_admin", db, "SELECT att.attname FROM pg_class c JOIN pg_attribute att ON att.attrelid = c.oid, "
             "aclexplode(att.attacl) a WHERE c.relname = 'recovery_mode_events' AND att.attnum > 0 "
             "AND a.grantee <> c.relowner") == []


def test_cross_tenant_denial(db):
    a, b = _seed_tenant(db, "a-" + uuid.uuid4().hex[:8]), _seed_tenant(db, "b-" + uuid.uuid4().hex[:8])
    for role in ("rf_api", "rf_worker"):
        assert q(role, db, "SELECT id FROM tenants", tenant=a) == [(a,)], role
        assert q(role, db, "SELECT count(*) FROM tenants WHERE id = %s", (b,), tenant=a) == [(0,)], role
        assert q(role, db, "SELECT count(*) FROM tenants") == [(0,)], role  # no tenant context, no rows
    with connect("rf_api", db, a) as conn:
        cur = conn.execute("UPDATE tenants SET revision = revision WHERE id = %s", (b,))
        assert cur.rowcount == 0
        conn.rollback()
    with connect("rf_relay", db) as conn:  # relay discovers outbox across tenants by design, nothing else
        assert conn.execute("SELECT count(*) FROM commands").fetchone() == (0,)
        conn.rollback()


def test_relay_has_narrow_grants(db):
    rows = q("rf_admin", db, "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
             "WHERE n.nspname = 'public' AND c.relkind IN ('r','v') AND (has_any_column_privilege('rf_relay', c.oid, 'SELECT') "
             "OR has_any_column_privilege('rf_relay', c.oid, 'UPDATE') OR has_any_column_privilege('rf_relay', c.oid, 'INSERT')) "
             "ORDER BY 1")
    assert [r[0] for r in rows] == ["alembic_version", "commands", "outbox", "reconciliations", "relay_command_status"]
    bad = q("rf_admin", db, "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' AND (has_table_privilege('rf_relay', c.oid, 'INSERT') "
            "OR has_table_privilege('rf_relay', c.oid, 'DELETE') OR has_table_privilege('rf_relay', c.oid, 'TRUNCATE') "
            "OR has_table_privilege('rf_relay', c.oid, 'UPDATE'))")
    assert bad == []


def test_grader_is_isolated(db):
    writes = q("rf_admin", db, "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
               "WHERE n.nspname = 'public' AND c.relkind = 'r' AND (has_table_privilege('rf_grader', c.oid, 'INSERT') "
               "OR has_table_privilege('rf_grader', c.oid, 'DELETE') OR has_table_privilege('rf_grader', c.oid, 'TRUNCATE') "
               "OR has_table_privilege('rf_grader', c.oid, 'UPDATE')) ORDER BY 1")
    assert [r[0] for r in writes] == ["eval_results"]
    col_updates = q("rf_admin", db, "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relkind = 'r' AND has_any_column_privilege('rf_grader', c.oid, 'UPDATE')")
    assert [r[0] for r in col_updates] == ["eval_runs"]
    assert q("rf_admin", db, "SELECT has_table_privilege('rf_grader', 'outbox', 'SELECT'), "
             "has_table_privilege('rf_grader', 'approvals', 'SELECT'), has_table_privilege('rf_grader', 'runs', 'SELECT')") == [(False, False, False)]


def test_runtime_roles_hold_no_sequence_privileges(db):
    rows = q("rf_admin", db, "SELECT c.relname, r FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, "
             "unnest(%s::text[]) r WHERE n.nspname = 'public' AND c.relkind = 'S' AND (has_sequence_privilege(r, c.oid, 'USAGE') "
             "OR has_sequence_privilege(r, c.oid, 'UPDATE') OR has_sequence_privilege(r, c.oid, 'SELECT'))", (list(RUNTIME),))
    assert rows == []


def test_rf_backup_is_read_only_with_sequence_state_pending_on_pr35(db):
    assert q("rf_admin", db, "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
             "WHERE n.nspname = 'public' AND c.relkind = 'r' AND NOT has_table_privilege('rf_backup', c.oid, 'SELECT')") == [(0,)]
    assert q("rf_admin", db, "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
             "WHERE n.nspname = 'public' AND c.relkind = 'r' AND (has_table_privilege('rf_backup', c.oid, 'INSERT') "
             "OR has_table_privilege('rf_backup', c.oid, 'UPDATE') OR has_table_privilege('rf_backup', c.oid, 'DELETE') "
             "OR has_table_privilege('rf_backup', c.oid, 'TRUNCATE'))") == [(0,)]
    seq = q("rf_admin", db, "SELECT bool_and(has_sequence_privilege('rf_backup', c.oid, 'SELECT')) FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind = 'S'")[0][0]
    if HAS_0004:
        assert seq is True
    else:
        assert seq is False, "revision 0004 absent but rf_backup already reads sequences: update this test"
        PENDING.append("rf_backup SELECT on sequences needs revision 0004 (PR #35); backup of identity watermarks fails without it")
    if not HAS_0004:
        PENDING.append("rf_backup default privileges for future tables need revision 0004 (PR #35)")
