"""Fixtures of the connector validation integration suite (TASK-23, ci-integration, T21 and T16 evidence).

Real systems, no mocks of the systems under test:
- PostgreSQL with the PRODUCTION Alembic revisions and service roles (the security suite fixture), as the
  RelayForge application database;
- a second scratch database loaded with the example enterprise schema and seed (examples/financial-reconciliation)
  and a physically read-only role built like `example_reader`, as the system that is validated;
- a real Temporal dev server and a real worker;
- real Presidio with the pinned spaCy model.
A missing RELAYFORGE_TEST_ADMIN_DSN or model is an error, never a skip. Every credential is generated at run time.
"""

from __future__ import annotations

import importlib.util
import secrets
import sys
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest
import pytest_asyncio
from psycopg import conninfo, sql
from temporalio.client import Client
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

ROOT = Path(__file__).resolve().parents[3]
SECURITY = ROOT / "tests" / "security"
EXAMPLE = ROOT / "examples" / "financial-reconciliation"
sys.path.insert(0, str(SECURITY))

from dbseed import h, ins, seed_tenant, u  # noqa: E402
from valhelpers import SpyResolver, manifest_for  # noqa: E402

from relayforge.application.connectors.validation import TargetFactory  # noqa: E402
from relayforge.infrastructure.credentials import FileSecretResolver  # noqa: E402
from relayforge.infrastructure.privacy import PresidioPrivacyFilter  # noqa: E402
from relayforge.worker.activities.validation import ValidationActivities, validation_activity_functions  # noqa: E402
from relayforge.worker.activities.validation_targets import SqlTargetFactory  # noqa: E402
from relayforge.worker.workflows.validation import WORKFLOWS  # noqa: E402

_spec = importlib.util.spec_from_file_location("security_conftest", SECURITY / "conftest.py")
assert _spec and _spec.loader
_sec = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_sec)
env = _sec.env  # session fixture: production schema, service roles, two seeded tenants

def _write_secret(directory: Path, ref: str, value: str) -> None:
    p = directory / ref
    p.write_text(value + "\n")
    p.chmod(0o600)


@pytest.fixture(scope="session")
def secret_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    d = tmp_path_factory.mktemp("val-secrets")
    d.chmod(0o700)
    return d


@pytest.fixture()
def spy(secret_dir: Path) -> SpyResolver:
    return SpyResolver(FileSecretResolver(secret_dir))


@pytest.fixture(scope="session")
def privacy() -> PresidioPrivacyFilter:
    return PresidioPrivacyFilter.create()


@pytest.fixture(scope="session")
def example_db(env: SimpleNamespace, secret_dir: Path) -> Iterator[SimpleNamespace]:  # noqa: F811
    """The validated system: the example schema and seed, a read-only role and a role that may write."""
    admin = env.super_dsn
    parts = conninfo.conninfo_to_dict(admin)
    db = "rf_val_ex_" + uuid.uuid4().hex[:8]
    sfx = uuid.uuid4().hex[:8]
    reader, writer = f"rf_val_reader_{sfx}", f"rf_val_writer_{sfx}"
    pw = {reader: secrets.token_urlsafe(24), writer: secrets.token_urlsafe(24)}
    _write_secret(secret_dir, "example-reader-password", pw[reader])
    _write_secret(secret_dir, "example-writer-password", pw[writer])
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))
    dsn = conninfo.make_conninfo(admin, dbname=db)
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute((EXAMPLE / "db" / "schema.sql").read_text())
        c.execute((EXAMPLE / "db" / "seed.sql").read_text())
        r, w = sql.Identifier(reader), sql.Identifier(writer)
        # Same attributes and grants as example_reader in examples/financial-reconciliation/db/roles.sql
        # (that file needs psql meta-commands, so the statements are repeated here).
        c.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT "
                          "NOREPLICATION CONNECTION LIMIT 10").format(r, sql.Literal(pw[reader])))
        c.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        c.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(r))
        c.execute(sql.SQL("GRANT SELECT ON settlement_ledger_v TO {}").format(r))
        c.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(r))
        c.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = '5s'").format(r))
        # A credential that is NOT read-only: it can read the view and create objects.
        c.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE").format(
            w, sql.Literal(pw[writer])))
        c.execute(sql.SQL("GRANT USAGE, CREATE ON SCHEMA public TO {}").format(w))
        c.execute(sql.SQL("GRANT SELECT ON settlement_ledger_v TO {}").format(w))
    yield SimpleNamespace(host=parts.get("host", "127.0.0.1"), port=int(parts.get("port", 5432)), dbname=db,
                          reader=reader, writer=writer, admin_dsn=dsn)
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(db)))
        for role in (reader, writer):
            c.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


@pytest.fixture()
def make_revision(env: SimpleNamespace, example_db: SimpleNamespace) -> Callable[..., SimpleNamespace]:  # noqa: F811
    """A new tenant with a connector revision, one READ capability and a PENDING validation report."""

    def make(*, read_ref: str = "example-reader-password", user: str | None = None, port: int | None = None,
             protocol: str = "SQL", state: str = "VALIDATING", write_ref: str | None = "example-writer-password",
             manifest: dict[str, Any] | None = None, revoked: bool = False) -> SimpleNamespace:
        with psycopg.connect(env.dsn["rf_admin"]) as c:
            t = seed_tenant(c, "val")
            connector, rev, cap, report = u(), u(), u(), u()
            ins(c, "connector_instances", tenant_id=t.tenant, id=connector, name=f"ledger-{connector.hex[:8]}",
                protocol=protocol, created_by=t.maker)
            config_hash = h()
            ins(c, "connector_revisions", tenant_id=t.tenant, id=rev, connector_id=connector, revision_no=1,
                lifecycle_state=state, manifest=manifest or manifest_for(example_db, user=user, port=port, protocol=protocol),
                manifest_hash=h(), config_hash=config_hash, adapter_fingerprint="fp-validation-test",
                read_secret_ref={"provider": "file", "ref": read_ref, "version": "1"},
                write_secret_ref=None if write_ref is None else {"provider": "file", "ref": write_ref, "version": "1"},
                network_scopes=[], trust_state="VERIFIED", created_by=t.maker,
                **({"revoked_by": t.maker, "revoked_at": datetime.now(UTC), "revoke_reason": "test"} if revoked else {}))
            ins(c, "capabilities", tenant_id=t.tenant, id=cap, connector_revision_id=rev, capability_key="ledger.read",
                capability_version=1, descriptor={}, descriptor_hash=h(), effect_class="READ", credential_class="READ",
                risk_class="LOW", idempotency_support="NONE", reconcile_support="NONE", external_fencing="NONE")
            ins(c, "validation_reports", tenant_id=t.tenant, id=report, subject_type="CONNECTOR_REVISION",
                subject_id=rev, config_hash=config_hash, requested_by=t.maker)
            c.commit()
        return SimpleNamespace(tenant=t.tenant, revision=rev, report=report, capability=cap, maker=t.maker,
                               connector=connector, config_hash=config_hash)

    return make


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


@pytest.fixture()
def run_worker(env: SimpleNamespace, client: Client) -> Callable[[TargetFactory], Any]:  # noqa: F811
    """Async context manager: a real worker with the validation workflow and activities on a fresh task queue."""

    @asynccontextmanager
    async def _run(targets: TargetFactory) -> AsyncIterator[str]:
        queue = "rf-val-" + uuid.uuid4().hex[:8]
        acts = ValidationActivities(env.dsn["rf_worker"], targets)
        async with Worker(client, task_queue=queue, workflows=WORKFLOWS, activities=validation_activity_functions(acts)):
            yield queue

    return _run


@pytest.fixture()
def real_targets(spy: SpyResolver, privacy: PresidioPrivacyFilter) -> SqlTargetFactory:
    return SqlTargetFactory(spy, privacy)
