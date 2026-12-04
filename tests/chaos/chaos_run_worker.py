"""A real run worker process for the chaos suite. Test code only.

It hosts the production RunWorkflow, run activities and deterministic-mode activities on a private task queue. Only the planner activity is a
test double, registered under the real name `planner.plan_next`, because no model is called in this suite. The
test kills this process with SIGKILL, so no handler, finally block or graceful worker shutdown runs.

Environment:
  RF_CHAOS_TEMPORAL  Temporal frontend host:port
  RF_CHAOS_DSN       rf_worker DSN
  RF_CHAOS_QUEUE     task queue
  RF_CHAOS_ENTERED   file written (with the step ID) when a planner attempt starts
  RF_CHAOS_RELEASE   optional file; the planner attempt returns RF_CHAOS_OUTCOME once it exists. Without it the
                     attempt never returns and dies with the process.
  RF_CHAOS_OUTCOME   planner outcome code to return (a retryable failure when it is not PROPOSAL_FINISH)
"""
import asyncio
import os
from pathlib import Path
from typing import Any

from temporalio import activity
from temporalio.client import Client
from temporalio.worker import Worker

from relayforge.worker.activities.deterministic import (
    DeterministicActivities,
    deterministic_activity_functions,
)
from relayforge.worker.activities.run_lifecycle import RunActivities, run_activity_functions
from relayforge.worker.workflows.run import RunWorkflow

ENTERED = Path(os.environ["RF_CHAOS_ENTERED"])
RELEASE = Path(os.environ["RF_CHAOS_RELEASE"]) if os.environ.get("RF_CHAOS_RELEASE") else None


def _mark_entered(step_id: str) -> None:
    ENTERED.write_text(step_id, encoding="utf-8")


def _released() -> bool:
    return RELEASE is not None and RELEASE.exists()


@activity.defn(name="planner.plan_next")
async def plan_next(inp: dict[str, Any]) -> dict[str, Any]:
    _mark_entered(str(inp["step_id"]))
    while not _released():  # noqa: ASYNC110 - the release comes from another process, through a file
        await asyncio.sleep(0.05)
    outcome = os.environ.get("RF_CHAOS_OUTCOME", "PROPOSAL_FINISH")
    return {"outcome": outcome} if outcome == "PROPOSAL_FINISH" else {"outcome": outcome, "retryable": True}


async def main() -> None:
    client = await Client.connect(os.environ["RF_CHAOS_TEMPORAL"])
    acts = RunActivities(os.environ["RF_CHAOS_DSN"], None)
    worker = Worker(client, task_queue=os.environ["RF_CHAOS_QUEUE"], workflows=[RunWorkflow],
                    activities=[*run_activity_functions(acts),
                                *deterministic_activity_functions(DeterministicActivities(os.environ["RF_CHAOS_DSN"])),
                                plan_next])
    await worker.run()


asyncio.run(main())
