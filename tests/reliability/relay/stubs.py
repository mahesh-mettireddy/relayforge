"""Test-only stand-in for the run workflow, which a later task implements. It records wake-up signals."""
from temporalio import workflow


@workflow.defn(name="RunWorkflow")
class RunWorkflowStub:
    def __init__(self) -> None:
        self._wakeups = 0
        self._finish = False

    @workflow.signal
    def command_wakeup(self, wake: dict[str, str | int | None]) -> None:
        self._wakeups += 1

    @workflow.signal
    def finish(self) -> None:
        self._finish = True

    @workflow.query
    def wakeups(self) -> int:
        return self._wakeups

    @workflow.run
    async def run(self, inp: dict[str, str]) -> str:
        await workflow.wait_condition(lambda: self._finish)
        return "finished"
