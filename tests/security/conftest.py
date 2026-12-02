"""Fixtures of the database security suite (T06, ci-security).

Needs a real PostgreSQL 16 superuser DSN in RELAYFORGE_TEST_ADMIN_DSN. A missing variable is an error, never a
skip, so a missing database can not be reported as a pass. The fixture creates the roles with random
passwords, creates a scratch database owned by rf_admin, applies the PRODUCTION Alembic revisions and seeds two
synthetic tenants.
"""
import os
import uuid
from types import SimpleNamespace

import psycopg
import pytest
from dbroles import create_database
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
    db = "rf_t06_" + uuid.uuid4().hex[:8]
    dsn = create_database(super_dsn, "rf_t06_", db)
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


@pytest.fixture()
def fresh(env):  # type: ignore[no-untyped-def]
    """A new synthetic tenant per test, so tests that change rows never disturb each other or the A/B isolation data."""
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        tenant = seed_tenant(c, "m")
        c.commit()
    return tenant
