"""Fixtures of the T15 reliability suite: a real PostgreSQL (production migrations, restricted roles) and a real
Temporal dev server. A missing RELAYFORGE_TEST_ADMIN_DSN is an error, never a skip (a missing database must not
read as a pass). Fakes are limited to crash injection around the gateway, in test code only.
"""
import os
import secrets
import sys
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest
import pytest_asyncio
from psycopg import conninfo, sql
from temporalio.client import Client
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "security"))
from dbseed import seed_tenant  # noqa: E402
from stubs import RunWorkflowStub  # noqa: E402

from relayforge.infrastructure.db.migrate import upgrade  # noqa: E402
from relayforge.worker.activities.reconcile import ReconcileActivities, ReconcileConfig  # noqa: E402
from relayforge.worker.workflows.reconciliation import ReconciliationWorkflow, RunRecoveryWorkflow  # noqa: E402


def pytest_configure(config: pytest.Config) -> None:
    # pytest is started from backend/ with ../tests, so the backend ini file is not the rootdir ini file
    config.addinivalue_line("markers", "requires_db: needs a real PostgreSQL, runs only in CI")


ROLES = ["rf_api", "rf_worker", "rf_relay", "rf_grader", "rf_admin", "rf_backup"]
BYPASS = {"rf_admin", "rf_backup"}


@pytest.fixture(scope="session")
def db() -> Iterator[SimpleNamespace]:
    super_dsn = os.environ["RELAYFORGE_TEST_ADMIN_DSN"]  # KeyError on purpose when absent
    pw = {r: secrets.token_urlsafe(24) for r in ROLES}
    name = "rf_t15_" + uuid.uuid4().hex[:8]
    with psycopg.connect(super_dsn, autocommit=True) as c:
        for r in ROLES:
            exists = c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (r,)).fetchone()
            bypass = "BYPASSRLS" if r in BYPASS else "NOBYPASSRLS"
            c.execute(
                sql.SQL(("ALTER" if exists else "CREATE") + " ROLE {} LOGIN NOSUPERUSER {} NOCREATEDB NOCREATEROLE PASSWORD {}")
                .format(sql.Identifier(r), sql.SQL(bypass), sql.Literal(pw[r]))
            )
        c.execute(sql.SQL("CREATE DATABASE {} OWNER rf_admin").format(sql.Identifier(name)))
    dsn = {r: conninfo.make_conninfo(super_dsn, dbname=name, user=r, password=pw[r]) for r in pw}
    upgrade(dsn["rf_admin"])
    yield SimpleNamespace(dsn=dsn)
    with psycopg.connect(super_dsn, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
        for r in ROLES:
            try:
                c.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(r)))
            except psycopg.Error:  # another scratch database still uses the role
                pass


@pytest.fixture()
def admin(db: SimpleNamespace) -> Iterator["psycopg.Connection"]:
    with psycopg.connect(db.dsn["rf_admin"], autocommit=True) as c:
        # the relay is cross-tenant by design, so each test starts without rows of earlier tests
        c.execute("DELETE FROM outbox")
        c.execute("DELETE FROM reconcile_queue")
        yield c


@pytest.fixture()
def tenant(db: SimpleNamespace, admin: "psycopg.Connection") -> SimpleNamespace:
    with psycopg.connect(db.dsn["rf_admin"]) as c:
        s = seed_tenant(c, "r")
        c.commit()
    admin.execute("DELETE FROM outbox")
    admin.execute("DELETE FROM reconcile_queue")
    return s


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def temporal() -> AsyncIterator[WorkflowEnvironment]:
    env = await WorkflowEnvironment.start_local()
    try:
        yield env
    finally:
        await env.shutdown()


@pytest.fixture(scope="session")
def task_queue() -> str:
    return "rf-t15-" + uuid.uuid4().hex[:8]


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def client(temporal: WorkflowEnvironment) -> Client:
    return temporal.client


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def worker(db: SimpleNamespace, client: Client, task_queue: str) -> AsyncIterator[Worker]:
    cfg = ReconcileConfig(task_queue=task_queue, recheck_seconds=3600.0, resignal_age_seconds=0.0)
    acts = ReconcileActivities(db.dsn["rf_worker"], client, cfg)
    w = Worker(
        client,
        task_queue=task_queue,
        workflows=[RunWorkflowStub, ReconciliationWorkflow, RunRecoveryWorkflow],
        activities=[acts.sweep, acts.recover_run],
    )
    async with w:
        yield w
