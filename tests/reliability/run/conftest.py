"""Fixtures of the run workflow reliability suite (T05, T14): a real PostgreSQL (production migrations,
restricted roles) and a real Temporal dev server. A missing RELAYFORGE_TEST_ADMIN_DSN is an error, never a skip.
Fakes exist only for the planner activity and the READ step executor, in test code.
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

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "security"))
from dbroles import create_database  # noqa: E402
from dbseed import seed_tenant  # noqa: E402

from relayforge.infrastructure.db.migrate import upgrade  # noqa: E402


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "requires_db: needs a real PostgreSQL, runs only in CI")


@pytest.fixture(scope="session")
def db() -> Iterator[SimpleNamespace]:
    super_dsn = os.environ["RELAYFORGE_TEST_ADMIN_DSN"]  # KeyError on purpose when absent
    name = "rf_t05_" + uuid.uuid4().hex[:8]
    dsn = create_database(super_dsn, "rf_t05_", name)
    upgrade(dsn["rf_admin"])
    yield SimpleNamespace(dsn=dsn)
    with psycopg.connect(super_dsn, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture()
def admin(db: SimpleNamespace) -> Iterator["psycopg.Connection"]:
    with psycopg.connect(db.dsn["rf_admin"], autocommit=True) as c:
        yield c


@pytest.fixture()
def tenant(db: SimpleNamespace) -> SimpleNamespace:
    with psycopg.connect(db.dsn["rf_admin"]) as c:
        s = seed_tenant(c, "w")
        c.commit()
    return s


@pytest.fixture()
def task_queue() -> str:
    return "rf-t05-" + uuid.uuid4().hex[:8]


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def temporal() -> AsyncIterator[WorkflowEnvironment]:
    env = await WorkflowEnvironment.start_local()
    try:
        yield env
    finally:
        await env.shutdown()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def client(temporal: WorkflowEnvironment) -> Client:
    return temporal.client
