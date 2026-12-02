"""Fixtures of the Forge adapter security suite (TASK-22, T21).

Real services, no mocks of the systems under test: a scratch PostgreSQL (RELAYFORGE_TEST_ADMIN_DSN, a missing
variable is an error, never a skip), the example ticket service and the example MCP server as local processes.
Every credential is generated at run time. No literal password, token or key exists in this suite.
"""

from __future__ import annotations

import asyncio
import http.client
import inspect
import json
import os
import secrets
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import psycopg
import pytest
from forgeutil import EXAMPLE, TENANT_A, TENANT_B, McpServer, Pg, Tickets, free_port, write_secret
from psycopg import conninfo, sql

from relayforge.infrastructure.credentials import FileSecretResolver


@pytest.fixture(scope="session")
def secret_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    d = tmp_path_factory.mktemp("secrets")
    d.chmod(0o700)
    return d


@pytest.fixture(scope="session")
def secrets_resolver(secret_dir: Path) -> FileSecretResolver:
    return FileSecretResolver(secret_dir)



@pytest.fixture(scope="session")
def pg(secret_dir: Path) -> Iterator[Pg]:
    admin = os.environ["RELAYFORGE_TEST_ADMIN_DSN"]  # KeyError on purpose when absent
    parts = conninfo.conninfo_to_dict(admin)
    db = "rf_forge_" + uuid.uuid4().hex[:8]
    reader_pw = secrets.token_urlsafe(24)
    reader = "rf_forge_reader_" + uuid.uuid4().hex[:8]  # unique, so a leftover role of an aborted run cannot clash
    write_secret(secret_dir, "example-reader-password", reader_pw)
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))
    dsn = conninfo.make_conninfo(admin, dbname=db)
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute((EXAMPLE / "db" / "schema.sql").read_text())
        c.execute((EXAMPLE / "db" / "seed.sql").read_text())
        # Same attributes and grants as example_reader in examples/financial-reconciliation/db/roles.sql
        # (that file needs psql meta-commands, so the statements are repeated here).
        r = sql.Identifier(reader)
        c.execute(
            sql.SQL(
                "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT"
                " NOREPLICATION CONNECTION LIMIT 10"
            ).format(r, sql.Literal(reader_pw))
        )
        c.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        c.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(r))
        c.execute(sql.SQL("GRANT SELECT ON settlement_ledger_v TO {}").format(r))
        c.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(r))
        c.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = '5s'").format(r))
        # A genuinely multi-tenant view for the tenant-scoping tests, and a slow one for the timeout test.
        c.execute("CREATE TABLE forge_items (tenant text NOT NULL, id int NOT NULL, title text NOT NULL)")
        c.execute(
            sql.SQL(
                "INSERT INTO forge_items VALUES ({a}, 1, 'item of A'), ({a}, 2, 'item of A too'),"
                " ({b}, 1, 'item of B')"
            ).format(a=sql.Literal(str(TENANT_A)), b=sql.Literal(str(TENANT_B)))
        )
        c.execute("CREATE VIEW forge_items_v AS SELECT tenant, id, title FROM forge_items")
        c.execute("CREATE VIEW forge_slow_v AS SELECT pg_sleep(3)::text AS slept")
        c.execute(sql.SQL("GRANT SELECT ON forge_items_v, forge_slow_v TO {}").format(r))
    yield Pg(parts.get("host", "127.0.0.1"), int(parts.get("port", 5432)), db, reader, dsn)  # type: ignore[arg-type]
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(db)))
        c.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(reader)))


def _start(module: str, env: dict[str, str], log: Path) -> subprocess.Popen[bytes]:
    # Output goes to a file: an unread pipe fills up and blocks the service after a few requests.
    with log.open("wb") as out:
        return subprocess.Popen([sys.executable, "-m", module], env=env, cwd=EXAMPLE,  # noqa: S603
                                stdout=out, stderr=subprocess.STDOUT)


def _wait(url: str, proc: subprocess.Popen[bytes], log: Path) -> None:
    for _ in range(150):
        if proc.poll() is not None:
            break
        try:
            if httpx.get(url, timeout=1).status_code == 200:
                return
        except httpx.TransportError:
            time.sleep(0.1)
    proc.kill()
    pytest.fail(f"service did not start: {log.read_text(errors='replace')[-500:]}")



@pytest.fixture(scope="session")
def tickets(secret_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Tickets]:
    read, write = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    write_secret(secret_dir, "tickets-read-token", read)
    wdir = tmp_path_factory.mktemp("ticketsvc")
    (wdir / "read").write_text(read)
    (wdir / "write").write_text(write)
    port = free_port()
    env = {
        **os.environ, "PYTHONPATH": str(EXAMPLE), "TICKETS_DB": str(wdir / "t.sqlite3"),
        "TICKETS_READ_TOKEN_FILE": str(wdir / "read"), "TICKETS_WRITE_TOKEN_FILE": str(wdir / "write"),
        "TICKETS_BIND": "127.0.0.1", "TICKETS_PORT": str(port),
    }
    proc = _start("ticket_service", env, wdir / "service.log")
    base = f"http://127.0.0.1:{port}"
    try:
        _wait(f"{base}/health", proc, wdir / "service.log")
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        body = json.dumps({"reference": "SYN-T-000001", "title": "Amount mismatch", "body": "synthetic"})
        conn.request("POST", "/tickets", body, {"Authorization": f"Bearer {write}",
                                                 "Content-Type": "application/json", "Idempotency-Key": "key-00000001"})
        ticket = json.loads(conn.getresponse().read())
        conn.close()
        yield Tickets(base, "tickets-read-token", read, write, int(ticket["id"]))
    finally:
        proc.terminate()
        proc.wait(timeout=10)



@pytest.fixture(scope="session")
def mcp_server(secret_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[McpServer]:
    token = secrets.token_urlsafe(24)
    write_secret(secret_dir, "mcp-token", token)
    tdir = tmp_path_factory.mktemp("mcpsvc")
    (tdir / "token").write_text(token)
    port = free_port()
    env = {
        **os.environ, "PYTHONPATH": str(EXAMPLE), "MCP_TOKEN_FILE": str(tdir / "token"), "MCP_PORT": str(port),
        "MCP_BIND": "127.0.0.1", "MCP_RATES_FILE": str(EXAMPLE / "data" / "reference_rates.csv"),
    }
    proc = _start("mcp_server", env, tdir / "service.log")
    base = f"http://127.0.0.1:{port}"
    try:
        _wait(f"{base}/health", proc, tdir / "service.log")
        yield McpServer(f"{base}/mcp", "mcp-token", token)
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem: pytest.Function) -> bool | None:
    """Run `async def` tests with asyncio.run (the project has no pytest-asyncio)."""
    if inspect.iscoroutinefunction(pyfuncitem.obj):
        args = {a: pyfuncitem.funcargs[a] for a in pyfuncitem._fixtureinfo.argnames}
        asyncio.run(pyfuncitem.obj(**args))
        return True
    return None
