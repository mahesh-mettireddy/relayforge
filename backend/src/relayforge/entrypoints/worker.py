"""Composition root of the worker process (D-A04). Binds concrete adapters to ports."""

import asyncio
import logging
import os
from datetime import timedelta

from temporalio.client import Client
from temporalio.worker import Worker

from relayforge.infrastructure.db.dsn import require_env, service_dsn
from relayforge.worker.activities.reconcile import ReconcileActivities, ReconcileConfig
from relayforge.worker.schedule import ensure_reconciliation_schedule
from relayforge.worker.workflows.reconciliation import ReconciliationWorkflow, RunRecoveryWorkflow, SweepInput


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    task_queue = require_env("TEMPORAL_TASK_QUEUE")
    client = await Client.connect(
        require_env("TEMPORAL_ADDRESS"), namespace=os.environ.get("TEMPORAL_NAMESPACE") or "default"
    )
    activities = ReconcileActivities(
        service_dsn("rf_worker", "pg_worker"), client, ReconcileConfig(task_queue)
    )
    await ensure_reconciliation_schedule(
        client,
        task_queue,
        timedelta(seconds=float(os.environ.get("RELAYFORGE_RECONCILE_INTERVAL_SECONDS") or 60)),
        SweepInput(),
    )
    worker = Worker(
        client,
        task_queue=task_queue,
        workflows=[ReconciliationWorkflow, RunRecoveryWorkflow],
        activities=[activities.sweep, activities.recover_run],
    )
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
