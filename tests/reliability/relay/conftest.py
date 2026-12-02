"""Fixtures of the T15 reliability suite: a real PostgreSQL (production migrations, restricted roles) and a real
Temporal dev server. A missing RELAYFORGE_TEST_ADMIN_DSN is an error, never a skip (a missing database must not
read as a pass). Fakes are limited to crash injection around the gateway, in test code only.
"""
import os
import sys
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest
import pytest_asyncio
from psycopg import sql
from temporalio.client import Client
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "security"))
from dbroles import create_database  # noqa: E402
from dbseed import seed_tenant  # noqa: E402
from stubs import RunWorkflowStub  # noqa: E402

from relayforge.infrastructure.db.migrate import upgrade  # noqa: E402
from relayforge.worker.activities.reconcile import ReconcileActivities, ReconcileConfig  # noqa: E402
from relayforge.worker.workflows.reconciliation import ReconciliationWorkflow, RunRecoveryWorkflow  # noqa: E402


def pytest_configure(config: pytest.Config) -> None:
    # pytest is started from backend/ with ../tests, so the backend ini file is not the rootdir ini file
    config.addinivalue_line("markers", "requires_db: needs a real PostgreSQL, runs only in CI")


@pytest.fixture(scope="session")
def db() -> Iterator[SimpleNamespace]:
    super_dsn = os.environ["RELAYFORGE_TEST_ADMIN_DSN"]  # KeyError on purpose when absent
    name = "rf_t15_" + uuid.uuid4().hex[:8]
    dsn = create_database(super_dsn, "rf_t15_", name)
    upgrade(dsn["rf_admin"])
    yield SimpleNamespace(dsn=dsn)
    with psycopg.connect(super_dsn, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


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
