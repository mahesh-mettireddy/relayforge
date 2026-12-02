"""Fixtures of the database security suite (T06, ci-security).

Needs a real PostgreSQL 16 superuser DSN in RELAYFORGE_TEST_ADMIN_DSN. A missing variable is an error, never a
skip, so a missing database can not be reported as a pass. The fixture creates the roles with random
passwords, creates a scratch database owned by rf_admin, applies the PRODUCTION Alembic revisions and seeds two
synthetic tenants.
"""
import os
import secrets
import uuid
from types import SimpleNamespace

import psycopg
import pytest
from dbseed import seed_tenant
from psycopg import conninfo, sql

from relayforge.infrastructure.db.migrate import upgrade

SERVICE_ROLES = ["rf_api", "rf_worker", "rf_relay", "rf_grader"]
BYPASS_ROLES = ["rf_admin", "rf_backup"]


def _dsn(base: str, **kw: str) -> str:
    return conninfo.make_conninfo(base, **kw)


@pytest.fixture(scope="session")
def env():  # type: ignore[no-untyped-def]
    super_dsn = os.environ["RELAYFORGE_TEST_ADMIN_DSN"]  # KeyError on purpose when absent
    pw = {r: secrets.token_urlsafe(24) for r in SERVICE_ROLES + BYPASS_ROLES}
    db = "rf_t06_" + uuid.uuid4().hex[:8]
    with psycopg.connect(super_dsn, autocommit=True) as c:
        for r in SERVICE_ROLES + BYPASS_ROLES:
            bypass = "BYPASSRLS" if r in BYPASS_ROLES else "NOBYPASSRLS"
            exists = c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (r,)).fetchone()
            verb = "ALTER" if exists else "CREATE"
            c.execute(sql.SQL(verb + " ROLE {} LOGIN NOSUPERUSER {} NOCREATEDB NOCREATEROLE PASSWORD {}")
                      .format(sql.Identifier(r), sql.SQL(bypass), sql.Literal(pw[r])))
        c.execute(sql.SQL("CREATE DATABASE {} OWNER rf_admin").format(sql.Identifier(db)))
    dsn = {r: _dsn(super_dsn, dbname=db, user=r, password=pw[r]) for r in pw}
    upgrade(dsn["rf_admin"])
    with psycopg.connect(dsn["rf_admin"]) as c:
        tenants = [seed_tenant(c, "a"), seed_tenant(c, "b")]
        c.execute("INSERT INTO security_audit_events (id, event_type) VALUES (%s, 'WORKSPACE_NOT_PERMITTED')",
                  (uuid.uuid4(),))
        c.commit()
    admin = psycopg.connect(dsn["rf_admin"], autocommit=True)  # catalog reads, one connection for speed
    yield SimpleNamespace(dsn=dsn, A=tenants[0], B=tenants[1], db=db, super_dsn=super_dsn, admin=admin)
    admin.close()
    with psycopg.connect(super_dsn, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(db)))
        for r in SERVICE_ROLES + BYPASS_ROLES:
            try:
                c.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(r)))
            except psycopg.Error:  # another scratch database still uses the role
                pass


@pytest.fixture()
def fresh(env):  # type: ignore[no-untyped-def]
    """A new synthetic tenant per test, so tests that change rows never disturb each other or the A/B isolation data."""
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        tenant = seed_tenant(c, "m")
        c.commit()
    return tenant
