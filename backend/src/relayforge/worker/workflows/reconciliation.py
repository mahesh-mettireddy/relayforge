"""Periodic reconciliation and run recovery workflows (REC-06, REC-W-01).

Deterministic: no database, clock or random access. Everything else is an activity, called by name so this
module imports nothing from infrastructure. Payloads are counts, IDs and status codes only (REC-W-02).
"""

from dataclasses import dataclass
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

RECONCILIATION_SCHEDULE_ID = "rf-reconciliation"
SWEEP_ACTIVITY = "reconcile_sweep"
RECOVER_ACTIVITY = "recover_run"


@dataclass
class SweepInput:
    batch_size: int = 50
    max_batches: int = 20


@dataclass
class SweepBatchResult:
    processed: int
    remaining: bool


@dataclass
class SweepResult:
    batches: int
    processed: int


@dataclass
class RecoveryInput:
    tenant_id: str
    run_id: str


_TIMEOUT = timedelta(minutes=5)
_RETRY = RetryPolicy(maximum_attempts=5, initial_interval=timedelta(seconds=1))


@workflow.defn(name="ReconciliationWorkflow")
class ReconciliationWorkflow:
    """Bounded batches: at most max_batches activities per run, then the next schedule tick continues."""

    @workflow.run
    async def run(self, inp: SweepInput) -> SweepResult:
        batches = 0
        processed = 0
        while batches < inp.max_batches:
            result: SweepBatchResult = await workflow.execute_activity(
                SWEEP_ACTIVITY,
                inp.batch_size,
                result_type=SweepBatchResult,
                start_to_close_timeout=_TIMEOUT,
                retry_policy=_RETRY,
            )
            batches += 1
            processed += result.processed
            if not result.remaining:
                break
        return SweepResult(batches=batches, processed=processed)


@workflow.defn(name="RunRecoveryWorkflow")
class RunRecoveryWorkflow:
    """Replacement execution for a run whose workflow is absent or closed (REC-06 b, D-A18)."""

    @workflow.run
    async def run(self, inp: RecoveryInput) -> str:
        status: str = await workflow.execute_activity(
            RECOVER_ACTIVITY, inp, result_type=str, start_to_close_timeout=_TIMEOUT, retry_policy=_RETRY
        )
        return status
