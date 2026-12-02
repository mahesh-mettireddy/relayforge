"""A probe workflow for the suite: runs one dispatch activity and one reconcile activity with a retry policy. Test code
only. It is the stand-in for the TASK-53 run workflow extension, which is not part of TASK-34."""
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from relayforge.worker.activities.dispatch import (
        DISPATCH_ACTIVITY,
        RECONCILE_ACTIVITY,
        DispatchInput,
        DispatchOutput,
    )

RETRY = RetryPolicy(initial_interval=timedelta(milliseconds=300), backoff_coefficient=1.0, maximum_attempts=12)


@workflow.defn(name="DispatchProbe")
class DispatchProbe:
    @workflow.run
    async def run(self, inp: DispatchInput) -> DispatchOutput:
        return await workflow.execute_activity(
            DISPATCH_ACTIVITY, inp, result_type=DispatchOutput, start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RETRY)


@workflow.defn(name="ReconcileProbe")
class ReconcileProbe:
    @workflow.run
    async def run(self, inp: DispatchInput) -> DispatchOutput:
        return await workflow.execute_activity(
            RECONCILE_ACTIVITY, inp, result_type=DispatchOutput, start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RETRY)
