"""Fixtures of the chaos suite (TEST_STRATEGY section 8, T05, T12, T15, T19): a real PostgreSQL with the production
migrations and restricted roles, a real Temporal dev server (`start_local`), and the real example ticket service as
a local process. Faults are real process kills (SIGKILL) or real state changes committed by another actor while a
run or a dispatch is interrupted. A missing RELAYFORGE_TEST_ADMIN_DSN is an error, never a skip.

The builders of the reliability suites are reused from their directories (dispatch scenarios, run rows, the
scripted planner), so the scenarios here and there share one definition of a valid run and a valid action.
"""
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.request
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chaosutil import HELPER_DIRS, REPO  # noqa: E402

for _d in reversed(HELPER_DIRS):
    if str(_d) not in sys.path:
        sys.path.insert(0, str(_d))

from dbroles import create_database  # noqa: E402
from dbseed import seed_tenant  # noqa: E402

from relayforge.infrastructure.db.migrate import upgrade  # noqa: E402

SERVICE_DIR = REPO / "examples" / "financial-reconciliation"


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "requires_db: needs a real PostgreSQL, runs only in CI")


@pytest.fixture(scope="session")
def db() -> Iterator[SimpleNamespace]:
    super_dsn = os.environ["RELAYFORGE_TEST_ADMIN_DSN"]  # KeyError on purpose when absent
    name = "rf_chaos_" + uuid.uuid4().hex[:8]
    dsn = create_database(super_dsn, "rf_chaos_", name)
    upgrade(dsn["rf_admin"])
    yield SimpleNamespace(dsn=dsn, super_dsn=super_dsn, name=name)
    with psycopg.connect(super_dsn, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture()
def admin(db: SimpleNamespace) -> Iterator["psycopg.Connection"]:
    with psycopg.connect(db.dsn["rf_admin"], autocommit=True) as c:
        yield c


@pytest.fixture()
def tenant(db: SimpleNamespace) -> SimpleNamespace:
    with psycopg.connect(db.dsn["rf_admin"]) as c:
        s = seed_tenant(c, "c")
        c.commit()
    s.dsn = db.dsn  # the activation helper publishes through the real service roles
    return s


@pytest.fixture()
def task_queue() -> str:
    return "rf-chaos-" + uuid.uuid4().hex[:8]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="session")
def tickets(tmp_path_factory: pytest.TempPathFactory) -> Iterator[SimpleNamespace]:
    """The real example ticket service (idempotent POST /tickets, lookup by idempotency key) as a local process."""
    d = tmp_path_factory.mktemp("tickets")
    read, write = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    (d / "read").write_text(read)
    (d / "write").write_text(write)
    port = _free_port()
    env = {
        "PATH": os.environ.get("PATH", ""), "TICKETS_DB": str(d / "t.sqlite3"),
        "TICKETS_READ_TOKEN_FILE": str(d / "read"), "TICKETS_WRITE_TOKEN_FILE": str(d / "write"),
        "TICKETS_PORT": str(port), "PYTHONPATH": str(SERVICE_DIR),
    }
    proc = subprocess.Popen([sys.executable, "-m", "ticket_service"], cwd=SERVICE_DIR, env=env,  # noqa: S603
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    end = time.monotonic() + 20
    while time.monotonic() < end:
        try:
            with urllib.request.urlopen(base + "/health", timeout=1):  # noqa: S310 - fixed local URL
                break
        except OSError:
            time.sleep(0.1)
    else:
        proc.kill()
        raise RuntimeError("ticket service did not start")
    yield SimpleNamespace(base=base, read=read, write=write, port=port)
    proc.terminate()
    proc.wait(timeout=10)


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def temporal() -> AsyncIterator[WorkflowEnvironment]:
    env = await WorkflowEnvironment.start_local(dev_server_existing_path=os.environ.get("RELAYFORGE_TEST_TEMPORAL_CLI"))
    try:
        yield env
    finally:
        await env.shutdown()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def client(temporal: WorkflowEnvironment) -> Client:
    return temporal.client


@pytest.fixture()
def temporal_target(client: Client) -> str:
    return client.service_client.config.target_host
