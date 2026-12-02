"""Composition root of the worker process (D-A04). Binds concrete adapters to ports.

Workflows and activities are listed in `relayforge.worker.registry`. A missing setting fails explicitly.
"""

import asyncio
import logging
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

import psycopg
from temporalio.client import Client
from temporalio.worker import Worker

from relayforge.application.shadow import ShadowSpec
from relayforge.domain.ids import CapabilityId, TenantContext
from relayforge.domain.policy import PolicySet
from relayforge.forge.registry import ForgeRegistry
from relayforge.infrastructure.context.gateway import PiGatewayClient
from relayforge.infrastructure.context.repository import PgContextStore
from relayforge.infrastructure.credentials import FileSecretResolver
from relayforge.infrastructure.db.dsn import (
    ConfigError,
    assert_least_privilege_role,
    require_env,
    service_dsn,
)
from relayforge.infrastructure.privacy.errors import PrivacyFilterError
from relayforge.infrastructure.privacy.presidio_filter import PresidioPrivacyFilter
from relayforge.worker.activities.model_budget import PgModelBudget
from relayforge.worker.activities.planner import PlannerActivities
from relayforge.worker.activities.reconcile import ReconcileActivities, ReconcileConfig
from relayforge.worker.activities.run_lifecycle import RunActivities
from relayforge.worker.activities.shadow import ShadowActivities
from relayforge.worker.activities.shadow_explain import ShadowExplainActivities
from relayforge.worker.activities.validation import ValidationActivities
from relayforge.worker.activities.validation_targets import SqlTargetFactory
from relayforge.worker.registry import build_registry
from relayforge.worker.schedule import ensure_reconciliation_schedule
from relayforge.worker.workflows.reconciliation import SweepInput

log = logging.getLogger("relayforge.worker")


def _secrets_dir() -> Path:
    return Path(os.environ.get("RELAYFORGE_SECRETS_DIR") or "/run/secrets")


def _gateway_secret() -> bytes:
    secrets_dir = _secrets_dir()
    try:
        return (secrets_dir / "gateway_hs256").read_text(encoding="utf-8").strip().encode("utf-8")
    except OSError as exc:
        raise ConfigError("cannot read the gateway_hs256 secret file") from exc


class _UnboundShadowState:
    """No store yet holds the shadow spec, the run's capability grants or the tenant policy.

    Each lookup fails explicitly instead of defaulting. The Forge registry is empty, so no read can run
    until they are bound."""

    async def policy_for(self, ctx: TenantContext) -> PolicySet:
        raise ConfigError("no shadow policy provider is bound")

    async def spec_for(self, ctx: TenantContext, spec_ref: str) -> ShadowSpec:
        raise ConfigError("no shadow spec provider is bound")

    async def grants_for(self, ctx: TenantContext, spec_ref: str) -> frozenset[CapabilityId]:
        raise ConfigError("no shadow grant provider is bound")


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    task_queue = require_env("TEMPORAL_TASK_QUEUE")
    address = require_env("TEMPORAL_ADDRESS")
    gateway_url = require_env("GATEWAY_URL")
    dsn = service_dsn("rf_worker", "pg_worker")
    gateway_secret = _gateway_secret()
    assert_least_privilege_role(dsn, "rf_worker")

    @asynccontextmanager
    async def connect() -> AsyncIterator["psycopg.AsyncConnection"]:
        async with await psycopg.AsyncConnection.connect(dsn) as conn:
            yield conn

    privacy = PresidioPrivacyFilter.create()  # fails closed when the spaCy model is absent (DEP-26)
    client = await Client.connect(address, namespace=os.environ.get("TEMPORAL_NAMESPACE") or "default")
    shadow_state = _UnboundShadowState()
    budget = PgModelBudget(dsn)
    planner = PlannerActivities(
        PgContextStore(connect),
        privacy,
        PiGatewayClient(gateway_url, gateway_secret),
        budget=budget,
    )
    registry = build_registry(
        reconcile=ReconcileActivities(dsn, client, ReconcileConfig(task_queue)),
        # No READ step executor is bound yet, so a READ step fails the run with READ_EXECUTOR_UNAVAILABLE.
        run=RunActivities(dsn),
        planner=planner,
        shadow=ShadowActivities(
            ForgeRegistry(shadow_state, privacy), shadow_state.spec_for, shadow_state.grants_for
        ),
        # TASK-55: the same planner pipeline explains a verified unmatched set (advisory only).
        shadow_explain=ShadowExplainActivities(dsn, planner, budget),
        # The resolver fails explicitly when the secrets directory is missing.
        validation=ValidationActivities(dsn, SqlTargetFactory(FileSecretResolver(_secrets_dir()), privacy)),
    )
    await ensure_reconciliation_schedule(
        client,
        task_queue,
        timedelta(seconds=float(os.environ.get("RELAYFORGE_RECONCILE_INTERVAL_SECONDS") or 60)),
        SweepInput(),
    )
    worker = Worker(
        client, task_queue=task_queue, workflows=registry.workflows, activities=registry.activities
    )
    log.info("worker started as rf_worker, temporal %s, task queue %s", address, task_queue)
    await worker.run()


def run() -> int:
    """Process entry. A missing setting exits 2 naming it. A missing privacy model exits 3 (fails closed)."""
    try:
        asyncio.run(main())
    except ConfigError as exc:
        sys.stderr.write(f"configuration error: {exc}\n")
        return 2
    except PrivacyFilterError as exc:
        sys.stderr.write(f"privacy filter unavailable, worker not started: {exc}\n")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(run())
