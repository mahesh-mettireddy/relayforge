"""Fixtures of the dispatch reliability suite (T12, T13, T15, T22): a real PostgreSQL (production migrations plus the
restricted roles), the real example ticket service as a local process, and a real
Temporal dev server. A missing RELAYFORGE_TEST_ADMIN_DSN is an error, never a skip.
"""
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.request
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest
import pytest_asyncio
from psycopg import sql
from temporalio.client import Client
from temporalio.testing import WorkflowEnvironment

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "security"))
sys.path.insert(0, str(HERE.parents[1] / "fixtures"))
sys.path.insert(0, str(HERE))
from dbroles import create_database  # noqa: E402
from dbseed import seed_tenant  # noqa: E402

from relayforge.infrastructure.db.migrate import upgrade  # noqa: E402

REPO = HERE.parents[2]
SERVICE_DIR = REPO / "examples" / "financial-reconciliation"


# Test-only fault injector: a row in test_audit_fault makes every audit insert of that event type fail (INV-19).
AUDIT_FAULT_DDL = """
CREATE TABLE test_audit_fault (event_type text PRIMARY KEY);
GRANT SELECT ON test_audit_fault TO rf_worker, rf_api;
CREATE FUNCTION test_audit_fault_fn() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM test_audit_fault WHERE event_type = NEW.event_type) THEN
    RAISE EXCEPTION 'injected audit failure for %', NEW.event_type;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER test_audit_fault_trg BEFORE INSERT ON audit_events
  FOR EACH ROW EXECUTE FUNCTION test_audit_fault_fn();
"""


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "requires_db: needs a real PostgreSQL, runs only in CI")
    config.addinivalue_line("markers", "t22: audit before/after the write and audit failure blocks the write (ci-security)")


def _scratch(prefix: str) -> SimpleNamespace:
    """A scratch database with the production migrations. Roles and their passwords come from dbroles, once per
    process, so no fixture invalidates the connection strings of another one."""
    super_dsn = os.environ["RELAYFORGE_TEST_ADMIN_DSN"]  # KeyError on purpose when absent
    name = prefix + uuid.uuid4().hex[:8]
    dsn = create_database(super_dsn, prefix, name)
    upgrade(dsn["rf_admin"])
    return SimpleNamespace(dsn=dsn, super_dsn=super_dsn, name=name)


def _drop(env: SimpleNamespace) -> None:
    with psycopg.connect(env.super_dsn, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(env.name)))


@pytest.fixture(scope="session")
def db() -> Iterator[SimpleNamespace]:
    env = _scratch("rf_dsp_")
    with psycopg.connect(env.dsn["rf_admin"], autocommit=True) as c:
        c.execute(AUDIT_FAULT_DDL)
    yield env
    _drop(env)


# Isolated databases for the negative recovery-state tests. They never share state with `db`, so the production
# guards of the normal database stay intact. Only these throwaway databases are altered, and only by their owner.
@pytest.fixture(scope="session")
def bare_db() -> Iterator[SimpleNamespace]:
    """Production migrations, then the recovery_mode tables dropped. Dispatch must fail closed."""
    env = _scratch("rf_dspb_")
    with psycopg.connect(env.dsn["rf_admin"], autocommit=True) as c:
        c.execute("DROP TABLE recovery_mode, recovery_mode_events")
    yield env
    _drop(env)


@pytest.fixture(scope="session")
def norow_db() -> Iterator[SimpleNamespace]:
    """Production migrations, then the platform row removed (the guard is disabled in this scratch database only)."""
    env = _scratch("rf_dspr_")
    with psycopg.connect(env.dsn["rf_admin"], autocommit=True) as c:
        c.execute("ALTER TABLE recovery_mode DISABLE TRIGGER recovery_mode_guard")
        c.execute("DELETE FROM recovery_mode WHERE tenant_id IS NULL")
    yield env
    _drop(env)


@pytest.fixture(scope="session")
def badstate_db() -> Iterator[SimpleNamespace]:
    """Production migrations, then a state value the code does not know (constraint and triggers dropped here only)."""
    env = _scratch("rf_dspv_")
    with psycopg.connect(env.dsn["rf_admin"], autocommit=True) as c:
        c.execute("ALTER TABLE recovery_mode DISABLE TRIGGER recovery_mode_guard")
        c.execute("ALTER TABLE recovery_mode DISABLE TRIGGER recovery_mode_audit")
        c.execute("ALTER TABLE recovery_mode DROP CONSTRAINT recovery_mode_state_check")
        c.execute("ALTER TABLE recovery_mode DROP CONSTRAINT recovery_mode_check")
        c.execute("UPDATE recovery_mode SET state = 'BOGUS' WHERE tenant_id IS NULL")
    yield env
    _drop(env)


@pytest.fixture()
def admin(db: SimpleNamespace) -> Iterator["psycopg.Connection"]:
    with psycopg.connect(db.dsn["rf_admin"], autocommit=True) as c:
        yield c


@pytest.fixture()
def tenant(db: SimpleNamespace) -> SimpleNamespace:
    with psycopg.connect(db.dsn["rf_admin"]) as c:
        s = seed_tenant(c, "w")
        c.commit()
    s.dsn = db.dsn  # the activation helper of dsp_support publishes through the real service roles
    return s


@pytest.fixture(autouse=True)
def _platform_mode_normal(db: SimpleNamespace) -> None:
    """Each test starts with the platform in NORMAL mode, whatever the previous test did."""
    with psycopg.connect(db.dsn["rf_admin"], autocommit=True) as c:
        # the guard trigger forbids deleting a row that is not NORMAL and requires the leave evidence
        c.execute(
            "UPDATE recovery_mode SET state = 'NORMAL', entered_at = NULL, entered_by = NULL, backup_id = NULL, "
            "left_at = now(), left_authorized_by = 'test-reset', report_sha256 = %s WHERE state <> 'NORMAL'",
            (b"\x00" * 32,),
        )
        c.execute("DELETE FROM recovery_mode WHERE tenant_id IS NOT NULL")


@pytest.fixture(autouse=True)
def _no_audit_fault(db: SimpleNamespace) -> None:
    with psycopg.connect(db.dsn["rf_admin"], autocommit=True) as c:
        c.execute("DELETE FROM test_audit_fault")


@pytest.fixture()
def audit_fault(db: SimpleNamespace) -> Iterator["Callable[[str], None]"]:
    def inject(event_type: str) -> None:
        with psycopg.connect(db.dsn["rf_admin"], autocommit=True) as c:
            c.execute("INSERT INTO test_audit_fault (event_type) VALUES (%s)", (event_type,))

    yield inject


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
        "PATH": os.environ.get("PATH", ""),
        "TICKETS_DB": str(d / "t.sqlite3"),
        "TICKETS_READ_TOKEN_FILE": str(d / "read"),
        "TICKETS_WRITE_TOKEN_FILE": str(d / "write"),
        "TICKETS_PORT": str(port),
        "PYTHONPATH": str(SERVICE_DIR),
    }
    proc = subprocess.Popen([sys.executable, "-m", "ticket_service"], cwd=SERVICE_DIR, env=env,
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
