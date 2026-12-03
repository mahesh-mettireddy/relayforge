"""Fixtures of the deterministic shadow journey (ADR-29): the first complete workflow, with real components.

Real: PostgreSQL with the PRODUCTION migrations and service roles (scram), the real API application served over
HTTP, a Temporal dev server, the real worker activities and workflows (RunWorkflow, ValidationWorkflow), real
Presidio with the pinned spaCy model, the real example enterprise schema and seed behind a physically
read-only role, the real example baseline script and real CSV files. Test doubles: the JWKS source of the API
tests (as in that suite) and a planner activity that counts calls (the deterministic path must make none).
RELAYFORGE_TEST_ADMIN_DSN is required. A missing variable or model is an error, never a skip.
"""

from __future__ import annotations

import importlib.util
import secrets
import shutil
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

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / "examples" / "financial-reconciliation"
API_DIR = ROOT / "tests" / "integration" / "api"
for extra in (API_DIR, ROOT / "tests" / "integration" / "shadow", ROOT / "tests" / "fixtures", ROOT / "tests" / "security"):
    sys.path.insert(0, str(extra))

_spec = importlib.util.spec_from_file_location("rf_api_suite_conftest", API_DIR / "conftest.py")
assert _spec is not None and _spec.loader is not None
_api = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_api)
env, keys, api = _api.env, _api.keys, _api.api  # the API suite fixtures: database, signing keys, running app

from shadowutil import LEDGER, SETTLEMENT, run_baseline  # noqa: E402

from relayforge.infrastructure.privacy import PresidioPrivacyFilter  # noqa: E402

pytestmark = pytest.mark.requires_db


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "requires_db: needs a real PostgreSQL, runs only in CI")


def _write_secret(directory: Path, ref: str, value: str) -> None:
    p = directory / ref
    p.write_text(value + "\n")
    p.chmod(0o600)


@pytest.fixture(scope="session")
def secret_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    d = tmp_path_factory.mktemp("journey-secrets")
    d.chmod(0o700)
    return d


@pytest.fixture(scope="session")
def privacy() -> PresidioPrivacyFilter:
    return PresidioPrivacyFilter.create()


@pytest.fixture(scope="session")
def example_db(env: SimpleNamespace, secret_dir: Path) -> Iterator[SimpleNamespace]:  # noqa: F811
    """The legacy system: the example schema and seed in its own database, read through `example_reader`'s grants."""
    admin = env.super_dsn
    parts = conninfo.conninfo_to_dict(admin)
    db = "rf_journey_ex_" + uuid.uuid4().hex[:8]
    reader = "rf_journey_reader_" + uuid.uuid4().hex[:8]
    password = secrets.token_urlsafe(24)
    _write_secret(secret_dir, "example-reader-password", password)
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))
    dsn = conninfo.make_conninfo(admin, dbname=db)
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute((EXAMPLE / "db" / "schema.sql").read_text())
        c.execute((EXAMPLE / "db" / "seed.sql").read_text())
        r = sql.Identifier(reader)  # the attributes and grants of example_reader in db/roles.sql
        c.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT "
                          "NOREPLICATION CONNECTION LIMIT 10").format(r, sql.Literal(password)))
        c.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        c.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(r))
        c.execute(sql.SQL("GRANT SELECT ON settlement_ledger_v TO {}").format(r))
        c.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(r))
        c.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = '5s'").format(r))
    yield SimpleNamespace(host=parts.get("host", "127.0.0.1"), port=int(parts.get("port", 5432)), dbname=db,
                          reader=reader, admin_dsn=dsn)
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(db)))
        c.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(reader)))


@pytest.fixture(scope="session")
def file_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The export directory: the example files and the output of the real baseline script over exactly them."""
    root = tmp_path_factory.mktemp("journey-exports")
    for name in (SETTLEMENT, "settlement_2026-12-01.psv", LEDGER):
        shutil.copy(EXAMPLE / "data" / name, root / name)
    run_baseline(root)
    return root


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def temporal() -> AsyncIterator[WorkflowEnvironment]:
    e = await WorkflowEnvironment.start_local()
    try:
        yield e
    finally:
        await e.shutdown()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def client(temporal: WorkflowEnvironment) -> Client:
    return temporal.client
