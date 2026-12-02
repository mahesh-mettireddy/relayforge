"""Temporal Schedule that starts the ReconciliationWorkflow (REC-06). Overlapping ticks are skipped."""

from datetime import timedelta

from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleAlreadyRunningError,
    ScheduleIntervalSpec,
    ScheduleOverlapPolicy,
    SchedulePolicy,
    ScheduleSpec,
)

from relayforge.worker.workflows.reconciliation import (
    RECONCILIATION_SCHEDULE_ID,
    ReconciliationWorkflow,
    SweepInput,
)


def reconciliation_schedule(task_queue: str, interval: timedelta, sweep: SweepInput) -> Schedule:
    return Schedule(
        action=ScheduleActionStartWorkflow(
            ReconciliationWorkflow.run,
            sweep,
            id="rf-reconciliation-run",
            task_queue=task_queue,
        ),
        spec=ScheduleSpec(intervals=[ScheduleIntervalSpec(every=interval)]),
        policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP),
    )


async def ensure_reconciliation_schedule(
    client: Client, task_queue: str, interval: timedelta, sweep: SweepInput
) -> None:
    """Idempotent: a second worker (or a restart) finds the schedule and leaves it alone."""
    try:
        await client.create_schedule(
            RECONCILIATION_SCHEDULE_ID, reconciliation_schedule(task_queue, interval, sweep)
        )
    except ScheduleAlreadyRunningError:
        return
