"""Composition root of the worker process (D-A04). Binds concrete adapters to ports.

Workflows and activities are listed in `relayforge.worker.registry`. A missing setting fails explicitly.
"""

import asyncio
import logging
import os
import signal
import socket
import sys
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AbstractContextManager, asynccontextmanager, contextmanager, suppress
from datetime import timedelta
from pathlib import Path
from typing import Any

import psycopg
from temporalio.client import Client
from temporalio.worker import Worker

from relayforge.application.dispatch import DispatchExecutor
from relayforge.application.ports.types import WriteCall
from relayforge.application.shadow import BaselineFormat
from relayforge.domain.ids import TenantContext
from relayforge.forge.write_gate import GateResult, require_open
from relayforge.infrastructure.activation import PgActivationStore, tenant_lister
from relayforge.infrastructure.context.gateway import PiGatewayClient
from relayforge.infrastructure.context.repository import PgContextStore
from relayforge.infrastructure.credentials import FileSecretResolver
from relayforge.infrastructure.db.dsn import (
    ConfigError,
    assert_least_privilege_role,
    require_env,
    service_dsn,
)
from relayforge.infrastructure.evaluation import PgGradingStore, PgRunLifecycle
from relayforge.infrastructure.policy import PgPolicyEvaluator
from relayforge.infrastructure.privacy.errors import PrivacyFilterError
from relayforge.infrastructure.privacy.presidio_filter import PresidioPrivacyFilter
from relayforge.worker.activities.activation_sweep import ActivationSweepActivities
from relayforge.worker.activities.deterministic import DeterministicActivities, DeterministicStepExecutor
from relayforge.worker.activities.dispatch import DispatchActivities
from relayforge.worker.activities.dispatch_db import PgDispatchStore
from relayforge.worker.activities.eval_baseline import (
    BASELINE_FORMAT_ENV,
    BASELINE_SCRIPT_ENV,
    SubprocessBaseline,
    UnboundBaseline,
    load_baseline_format,
)
from relayforge.worker.activities.eval_reader import BaselineProvider, FrozenCaseRunner
from relayforge.worker.activities.eval_run import EvalActivities
from relayforge.worker.activities.model_budget import PgModelBudget
from relayforge.worker.activities.planner import PlannerActivities
from relayforge.worker.activities.reconcile import ReconcileActivities, ReconcileConfig
from relayforge.worker.activities.run_lifecycle import RunActivities
from relayforge.worker.activities.shadow import ShadowActivities
from relayforge.worker.activities.shadow_adapters import FILE_ROOTS_ENV, FileRoots
from relayforge.worker.activities.shadow_binding import PersistedShadowState
from relayforge.worker.activities.shadow_explain import ShadowExplainActivities
from relayforge.worker.activities.sql_read_step import CiSqlReadStepExecutor
from relayforge.worker.activities.validation import ValidationActivities
from relayforge.worker.activities.validation_local import PlatformTargetFactory
from relayforge.worker.activities.validation_targets import SqlTargetFactory
from relayforge.worker.registry import build_registry
from relayforge.worker.schedule import ensure_activation_sweep_schedule, ensure_reconciliation_schedule
from relayforge.worker.workflows.activation_sweep import ActivationSweepInput
from relayforge.worker.workflows.reconciliation import SweepInput

log = logging.getLogger("relayforge.worker")
WRITE_ENABLE_ENV = "RELAYFORGE_ENABLE_WRITE_CAPABILITY"
WRITE_EVIDENCE_ENV = "RELAYFORGE_WRITE_GATE_EVIDENCE_FILE"


async def _run_until_terminated(worker: Worker) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    try:
        loop.add_signal_handler(signal.SIGTERM, stop.set)
    except NotImplementedError:
        # Event loops without POSIX signal handlers retain the SDK's cancellation behavior.
        await worker.run()
        return
    async def shutdown_on_signal() -> None:
        await stop.wait()
        await worker.shutdown()

    shutdown = asyncio.create_task(shutdown_on_signal())
    try:
        await worker.run()
    finally:
        loop.remove_signal_handler(signal.SIGTERM)
        shutdown.cancel()
        with suppress(asyncio.CancelledError):
            await shutdown


def _secrets_dir() -> Path:
    return Path(os.environ.get("RELAYFORGE_SECRETS_DIR") or "/run/secrets")


def _gateway_secret() -> bytes:
    secrets_dir = _secrets_dir()
    try:
        return (secrets_dir / "gateway_hs256").read_text(encoding="utf-8").strip().encode("utf-8")
    except OSError as exc:
        raise ConfigError("cannot read the gateway_hs256 secret file") from exc


class _NoWriteAdapter:
    """The executor of this worker has no write path. `dispatch.action` is not registered, and if a call ever
    reached the adapter it fails before anything leaves the process (ADR-22)."""

    def guarantees(self) -> Any:
        raise ConfigError("the write capability is not registered")

    async def validate(self, call: WriteCall) -> Any:
        raise ConfigError("the write capability is not registered")

    async def dispatch(self, ctx: TenantContext, call: WriteCall) -> Any:
        raise ConfigError("the write capability is not registered")


def resolve_write_gate(env: Mapping[str, str]) -> GateResult | None:
    """None keeps `dispatch.action` unregistered (the default). A deployment that asks for the write
    capability
    gets it only through the ADR-22 gate: a closed gate stops the worker at start (`WriteGateClosed`), and an
    open gate still stops it until a production policy evaluator and write adapter are bound, because
    nothing in
    this composition root can build them yet."""
    if env.get(WRITE_ENABLE_ENV, "").strip().lower() not in ("1", "true", "yes", "on"):
        log.info("the write capability is not registered (ADR-22)")
        return None
    require_open(env.get(WRITE_EVIDENCE_ENV))  # raises WriteGateClosed
    raise ConfigError(
        "the ADR-22 gate is open but this worker binds no production policy evaluator or write adapter"
    )


def sync_connect(dsn: str) -> Callable[[], AbstractContextManager[Any]]:
    @contextmanager
    def connect() -> Any:
        with psycopg.connect(dsn) as conn:
            yield conn

    return connect


def build_baseline(env: Mapping[str, str]) -> tuple[BaselineProvider, BaselineFormat]:
    script = env.get(BASELINE_SCRIPT_ENV, "")
    if not script:
        log.warning("no evaluation baseline is configured (%s)", BASELINE_SCRIPT_ENV)
        return UnboundBaseline(), BaselineFormat(category_map={})
    fmt_file = env.get(BASELINE_FORMAT_ENV, "")
    if not fmt_file:
        raise ConfigError(f"{BASELINE_FORMAT_ENV} is required with {BASELINE_SCRIPT_ENV}")
    return SubprocessBaseline(Path(script)), load_baseline_format(Path(fmt_file))


def build_eval_activities(worker_dsn: str, grader_dsn: str, env: Mapping[str, str]) -> EvalActivities:
    """The grader credential is used only by this activity's grading store (EVAL-06)."""
    baseline, baseline_format = build_baseline(env)
    return EvalActivities(
        PgRunLifecycle(sync_connect(worker_dsn)),
        PgGradingStore(sync_connect(grader_dsn)),
        FrozenCaseRunner(baseline, baseline_format),
    )


def build_action_activities(dsn: str) -> DispatchActivities:
    """Reads and verification only. No reconciler or verifier adapter is bound, so a look-up ends as
    NO_TRUSTWORTHY_LOOKUP (REC-03) and only an authorized attestation can resolve an unknown outcome."""
    executor = DispatchExecutor(
        PgDispatchStore(dsn),
        _NoWriteAdapter(),
        PgPolicyEvaluator(sync_connect(dsn)),
        worker_id=f"{socket.gethostname()}-{os.getpid()}",
    )
    return DispatchActivities(executor)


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
    secrets = FileSecretResolver(_secrets_dir())  # fails explicitly when the secrets directory is missing
    try:
        file_roots = FileRoots.parse(os.environ.get(FILE_ROOTS_ENV, ""))
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc
    shadow_state = PersistedShadowState(dsn, secrets, privacy, file_roots)
    budget = PgModelBudget(dsn)
    planner = PlannerActivities(
        PgContextStore(connect),
        privacy,
        PiGatewayClient(gateway_url, gateway_secret),
        budget=budget,
    )
    # TASK-55: the same planner pipeline explains a verified unmatched set (advisory only).
    shadow_explain = ShadowExplainActivities(dsn, planner, budget)
    write_gate = resolve_write_gate(os.environ)
    grader_dsn = service_dsn("rf_grader", "pg_grader")  # explicit failure when the secret file is missing
    registry = build_registry(
        reconcile=ReconcileActivities(dsn, client, ReconcileConfig(task_queue)),
        run=RunActivities(
            dsn,
            CiSqlReadStepExecutor(dsn, secrets, privacy),
            deterministic=DeterministicStepExecutor(dsn, secrets, privacy, file_roots),
        ),
        planner=planner,
        shadow=ShadowActivities(None, None, None, loader=shadow_state.load),
        shadow_explain=shadow_explain,
        deterministic=DeterministicActivities(dsn, shadow_explain),
        # The resolver fails explicitly when the secrets directory is missing.
        validation=ValidationActivities(
            dsn, PlatformTargetFactory(SqlTargetFactory(secrets, privacy), secrets, privacy, file_roots)
        ),
        eval_run=build_eval_activities(dsn, grader_dsn, os.environ),
        activation=ActivationSweepActivities(
            PgActivationStore(sync_connect(dsn), bump_revision=False), tenant_lister(sync_connect(dsn))
        ),
        actions=build_action_activities(dsn),
        write_gate=write_gate,
    )
    await ensure_reconciliation_schedule(
        client,
        task_queue,
        timedelta(seconds=float(os.environ.get("RELAYFORGE_RECONCILE_INTERVAL_SECONDS") or 60)),
        SweepInput(),
    )
    await ensure_activation_sweep_schedule(
        client,
        task_queue,
        timedelta(seconds=float(os.environ.get("RELAYFORGE_ACTIVATION_SWEEP_INTERVAL_SECONDS") or 60)),
        ActivationSweepInput(),
    )
    limits = concurrency_options(os.environ)
    worker = Worker(
        client, task_queue=task_queue, workflows=registry.workflows, activities=registry.activities,
        max_concurrent_activities=limits.get("max_concurrent_activities"),
        max_concurrent_workflow_tasks=limits.get("max_concurrent_workflow_tasks"),
        # Request activity cancellation before Compose's 30-second process termination deadline.
        graceful_shutdown_timeout=timedelta(seconds=20),
    )
    log.info("worker started as rf_worker, temporal %s, task queue %s", address, task_queue)
    await _run_until_terminated(worker)


_CONCURRENCY_ENV = {
    "max_concurrent_activities": "RELAYFORGE_WORKER_MAX_CONCURRENT_ACTIVITIES",
    "max_concurrent_workflow_tasks": "RELAYFORGE_WORKER_MAX_CONCURRENT_WORKFLOW_TASKS",
}


def concurrency_options(env: Mapping[str, str]) -> dict[str, int]:
    """Worker concurrency limits from the environment. An unset or empty variable keeps the SDK default."""
    options: dict[str, int] = {}
    for option, name in _CONCURRENCY_ENV.items():
        raw = (env.get(name) or "").strip()
        if not raw:
            continue
        if not raw.isascii() or not raw.isdigit() or int(raw) < 1:
            raise ConfigError(f"{name} must be a positive whole number")
        options[option] = int(raw)
    return options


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
