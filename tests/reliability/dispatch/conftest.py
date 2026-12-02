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
from psycopg import conninfo, sql
from temporalio.client import Client
from temporalio.testing import WorkflowEnvironment

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "security"))
sys.path.insert(0, str(HERE))
from dbseed import seed_tenant  # noqa: E402

from relayforge.infrastructure.db.migrate import upgrade  # noqa: E402

REPO = HERE.parents[2]
SERVICE_DIR = REPO / "examples" / "financial-reconciliation"
ROLES = ["rf_api", "rf_worker", "rf_relay", "rf_grader", "rf_admin", "rf_backup"]
BYPASS = {"rf_admin", "rf_backup"}


# Test-only fault injector: a row in test_audit_fault makes every audit insert of that event type fail (INV-19).
AUDIT_FAULT_DDL = """
CREATE TABLE test_audit_fault (event_type text PRIMARY KEY);
GRANT SELECT ON test_audit_fault TO rf_worker;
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


@pytest.fixture(scope="session")
def role_passwords() -> dict[str, str]:
    """One password per role for the whole session. Roles are cluster-wide, so every scratch database must reuse them:
    a second ALTER ROLE would invalidate the first database's connection strings under password authentication."""
    return {r: secrets.token_urlsafe(24) for r in ROLES}


def _create_database(super_dsn: str, prefix: str, pw: dict[str, str]) -> tuple[str, dict[str, str]]:
    name = prefix + uuid.uuid4().hex[:8]
    with psycopg.connect(super_dsn, autocommit=True) as c:
        for r in ROLES:
            exists = c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (r,)).fetchone()
            bypass = "BYPASSRLS" if r in BYPASS else "NOBYPASSRLS"
            c.execute(
                sql.SQL(
                    ("ALTER" if exists else "CREATE")
                    + " ROLE {} LOGIN NOSUPERUSER {} NOCREATEDB NOCREATEROLE PASSWORD {}"
                ).format(sql.Identifier(r), sql.SQL(bypass), sql.Literal(pw[r]))
            )
        c.execute(sql.SQL("CREATE DATABASE {} OWNER rf_admin").format(sql.Identifier(name)))
    dsn = {r: conninfo.make_conninfo(super_dsn, dbname=name, user=r, password=pw[r]) for r in pw}
    return name, dsn


@pytest.fixture(scope="session")
def db(role_passwords: dict[str, str]) -> Iterator[SimpleNamespace]:
    super_dsn = os.environ["RELAYFORGE_TEST_ADMIN_DSN"]  # KeyError on purpose when absent
    name, dsn = _create_database(super_dsn, "rf_dsp_", role_passwords)
    upgrade(dsn["rf_admin"])
    with psycopg.connect(dsn["rf_admin"], autocommit=True) as c:
        c.execute(AUDIT_FAULT_DDL)
    yield SimpleNamespace(dsn=dsn, super_dsn=super_dsn, name=name)
    with psycopg.connect(super_dsn, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
        for r in ROLES:
            try:
                c.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(r)))
            except psycopg.Error:  # another scratch database still uses the role
                pass


@pytest.fixture(scope="session")
def bare_db(role_passwords: dict[str, str]) -> Iterator[SimpleNamespace]:
    """Production migrations, then the recovery_mode tables dropped by their owner. Proves dispatch fails closed
    without the flag."""
    super_dsn = os.environ["RELAYFORGE_TEST_ADMIN_DSN"]
    name, dsn = _create_database(super_dsn, "rf_dspb_", role_passwords)
    upgrade(dsn["rf_admin"])
    with psycopg.connect(dsn["rf_admin"], autocommit=True) as c:
        c.execute("DROP TABLE recovery_mode, recovery_mode_events")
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
        s = seed_tenant(c, "w")
        c.commit()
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
    env = await WorkflowEnvironment.start_local()
    try:
        yield env
    finally:
        await env.shutdown()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def client(temporal: WorkflowEnvironment) -> Client:
    return temporal.client
