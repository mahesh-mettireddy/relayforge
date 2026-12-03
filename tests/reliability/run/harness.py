"""Starts a real worker with the run workflow and activities on a private task queue."""
import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

from fakes import ScriptedPlanner, ScriptedReader
from rundb import start_arg, workflow_id
from temporalio.client import Client, WorkflowHandle
from temporalio.worker import Worker

from relayforge.worker.activities.deterministic import (
    DeterministicActivities,
    deterministic_activity_functions,
)
from relayforge.worker.activities.run_lifecycle import RunActivities, run_activity_functions
from relayforge.worker.workflows.run import RunWorkflow


@asynccontextmanager
async def run_worker(client: Client, db: SimpleNamespace, task_queue: str, planner: ScriptedPlanner,
                     reader: ScriptedReader | None = None) -> AsyncIterator[Worker]:
    acts = RunActivities(db.dsn["rf_worker"], reader)
    w = Worker(client, task_queue=task_queue, workflows=[RunWorkflow],
               activities=[*run_activity_functions(acts),
                                *deterministic_activity_functions(DeterministicActivities(db.dsn["rf_worker"])),
                                planner.plan_next])
    async with w:
        yield w


async def start_run(client: Client, t: SimpleNamespace, run: uuid.UUID, task_queue: str) -> WorkflowHandle[Any, Any]:
    return await client.start_workflow("RunWorkflow", start_arg(t, run), id=workflow_id(t, run), task_queue=task_queue)


async def signal_wakeup(handle: WorkflowHandle[Any, Any]) -> None:
    await handle.signal("command_wakeup", {"tenant_id": None, "run_id": None, "watermark": 1})


async def until(predicate: Any, limit: float = 30.0) -> None:
    """Poll a sync predicate until it holds. A timeout fails the test with the last state in the message."""
    loop = asyncio.get_running_loop()
    end = loop.time() + limit
    while loop.time() < end:
        if predicate():
            return
        await asyncio.sleep(0.1)
    raise AssertionError("condition not reached in time")
