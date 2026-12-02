"""Fixtures of the shadow comparison integration suite (TASK-27, T03, T16).

Real services and real artifacts: a scratch PostgreSQL (RELAYFORGE_TEST_ADMIN_DSN, a missing variable is an
error, never a skip) loaded with the example schema and seed behind a physically read-only role, the example
baseline script run as a subprocess, and the real file and SQL adapters behind the Forge registry. The only
test double is the privacy port (PassThrough), because Presidio has its own suites. Every credential is
generated at run time. No literal password exists in this suite.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import secrets
import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import conninfo, sql
from shadowutil import EXAMPLE, LEDGER, SETTLEMENT, Env, run_baseline

from relayforge.infrastructure.credentials import FileSecretResolver


@pytest.fixture
def env(_database: Env) -> Iterator[Env]:
    """Every test starts from the seed: the admin connection restores any row a test changed."""
    yield _database
    with psycopg.connect(_database.admin_dsn, autocommit=True) as c:
        c.execute("TRUNCATE ledger_entries RESTART IDENTITY")
        c.execute((EXAMPLE / "db" / "seed.sql").read_text())


@pytest.fixture(scope="session")
def _database(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Env]:
    admin = os.environ["RELAYFORGE_TEST_ADMIN_DSN"]  # KeyError on purpose when absent
    parts = conninfo.conninfo_to_dict(admin)
    secret_dir = tmp_path_factory.mktemp("secrets")
    secret_dir.chmod(0o700)
    db = "rf_shadow_" + uuid.uuid4().hex[:8]
    reader = "rf_shadow_reader_" + uuid.uuid4().hex[:8]
    pw = secrets.token_urlsafe(24)
    p = secret_dir / "example-reader-password"
    p.write_text(pw + "\n")
    p.chmod(0o600)
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))
    dsn = conninfo.make_conninfo(admin, dbname=db)
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute((EXAMPLE / "db" / "schema.sql").read_text())
        c.execute((EXAMPLE / "db" / "seed.sql").read_text())
        r = sql.Identifier(reader)  # same attributes and grants as example_reader in db/roles.sql
        c.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT"
                          " NOREPLICATION CONNECTION LIMIT 10").format(r, sql.Literal(pw)))
        c.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        c.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(r))
        c.execute(sql.SQL("GRANT SELECT ON settlement_ledger_v TO {}").format(r))
        c.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(r))
        c.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = '5s'").format(r))
    yield Env(parts.get("host", "127.0.0.1"), int(parts.get("port", 5432)), db, reader, pw,  # type: ignore[arg-type]
              dsn, FileSecretResolver(secret_dir))
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(db)))
        c.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(reader)))


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """A fresh file root with copies of the example files and the baseline output over exactly those files."""
    for name in (SETTLEMENT, "settlement_2026-12-01.psv", LEDGER):
        shutil.copy(EXAMPLE / "data" / name, tmp_path / name)
    run_baseline(tmp_path)
    return tmp_path


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem: pytest.Function) -> bool | None:
    """Run `async def` tests with asyncio.run."""
    if inspect.iscoroutinefunction(pyfuncitem.obj):
        args = {a: pyfuncitem.funcargs[a] for a in pyfuncitem._fixtureinfo.argnames}
        asyncio.run(pyfuncitem.obj(**args))
        return True
    return None
