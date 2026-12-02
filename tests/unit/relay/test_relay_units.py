"""Pure unit tests of the relay and reconciler building blocks (no database, no Temporal)."""
import re
import uuid
from pathlib import Path

import pytest

from relayforge.infrastructure.db.dsn import ConfigError, service_dsn
from relayforge.infrastructure.outbox.gateway import SendOutcome
from relayforge.infrastructure.outbox.relay import (
    SIGNAL_KINDS,
    START_KINDS,
    OutboxRelay,
    RelayConfig,
    run_workflow_id,
)
from relayforge.worker.activities.reconcile import recovery_workflow_id

MIGRATION = Path(__file__).resolve().parents[3] / "backend" / "migrations" / "sql" / "0001_tables.sql"


class _NoGateway:
    async def start(self, *a: object) -> SendOutcome:  # pragma: no cover
        raise AssertionError

    async def signal(self, *a: object) -> SendOutcome:  # pragma: no cover
        raise AssertionError


def test_every_outbox_kind_of_the_schema_has_a_delivery_mapping() -> None:
    text = MIGRATION.read_text(encoding="utf-8")
    block = text[text.index("CREATE TABLE outbox"):]
    kinds = set(re.findall(r"'([A-Z_]+)'", block[: block.index("workflow_id text")]))
    assert kinds == set(START_KINDS) | set(SIGNAL_KINDS)


def test_workflow_ids_follow_the_documented_equation() -> None:
    t, r = uuid.uuid4(), uuid.uuid4()
    assert run_workflow_id(t, r) == f"rf-run-{t}-{r}"
    assert recovery_workflow_id(t, r, 2) == f"recon:{t}:{r}:2"
    assert recovery_workflow_id(t, r, 1) != run_workflow_id(t, r)


def test_backoff_grows_is_capped_and_jittered_within_a_quarter() -> None:
    relay = OutboxRelay(_NoGateway(), RelayConfig("o", "q", backoff_base_seconds=2.0, backoff_cap_seconds=30.0))
    for attempt, base in ((1, 2.0), (2, 4.0), (3, 8.0), (4, 16.0), (5, 30.0), (50, 30.0)):
        for _ in range(20):
            assert base <= relay.backoff_seconds(attempt) <= base * 1.25


def test_missing_database_configuration_fails_explicitly(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("RELAYFORGE_SECRETS_DIR", str(tmp_path))
    with pytest.raises(ConfigError, match="pg_relay"):
        service_dsn("rf_relay", "pg_relay")
    (tmp_path / "pg_relay").write_text("synthetic-secret\n", encoding="utf-8")
    monkeypatch.delenv("RELAYFORGE_PG_HOST", raising=False)
    with pytest.raises(ConfigError, match="RELAYFORGE_PG_HOST"):
        service_dsn("rf_relay", "pg_relay")
    monkeypatch.setenv("RELAYFORGE_PG_HOST", "db.invalid")
    monkeypatch.setenv("RELAYFORGE_PG_DATABASE", "relayforge")
    assert "user=rf_relay" in service_dsn("rf_relay", "pg_relay")
