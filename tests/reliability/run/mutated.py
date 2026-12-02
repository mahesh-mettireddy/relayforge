"""A deliberately non-deterministic variant of the run workflow, for the replay test. Imports only temporalio so
the workflow sandbox can load this module."""
from datetime import timedelta

from temporalio import workflow


@workflow.defn(name="RunWorkflow")
class ReorderedRunWorkflow:
    """Runs the limits check before the command boundary, which the recorded history does not contain."""

    @workflow.run
    async def run(self, inp: dict[str, str]) -> str:
        ref = {"tenant_id": inp["tenant_id"], "run_id": inp["run_id"]}
        await workflow.execute_activity("run.start", ref, start_to_close_timeout=timedelta(seconds=5))
        await workflow.execute_activity("run.enforce_limits", ref, start_to_close_timeout=timedelta(seconds=5))
        return "FAILED"
