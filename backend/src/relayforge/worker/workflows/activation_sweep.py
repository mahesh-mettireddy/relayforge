"""Activation sweep workflow (TASK-37, STM-V-02, STM-V-04). Workflow type `ActivationSweepWorkflow`.

A Temporal Schedule starts it (`worker/schedule.py`). It lists the tenants that hold a live activation
and runs
the sweep (expiry, drift, unprocessed invalidation log, stale context envelopes) once per tenant. A failure of
one tenant never skips another: it is counted and reported in the result. Deterministic: no I/O here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

ACTIVATION_SWEEP_SCHEDULE_ID = "rf-activation-sweep"
ACTIVATION_SWEEP_WORKFLOW_ID = "rf-activation-sweep-run"
LIST_TENANTS_ACTIVITY = "activation.list_tenants"
SWEEP_TENANT_ACTIVITY = "activation.sweep"


@dataclass
class ActivationSweepInput:
    max_tenants: int = 500


@dataclass
class ActivationSweepTenant:
    tenant_id: str


@dataclass
class ActivationSweepCounts:
    tenant_id: str
    expired: int
    stale: int
    envelopes: int


@dataclass
class ActivationSweepResult:
    tenants: int = 0
    expired: int = 0
    stale: int = 0
    envelopes: int = 0
    failed: list[str] = field(default_factory=list)


_TIMEOUT = timedelta(minutes=2)
_RETRY = RetryPolicy(maximum_attempts=3, initial_interval=timedelta(seconds=1))


@workflow.defn(name="ActivationSweepWorkflow")
class ActivationSweepWorkflow:
    @workflow.run
    async def run(self, inp: ActivationSweepInput) -> ActivationSweepResult:
        tenants: list[str] = await workflow.execute_activity(
            LIST_TENANTS_ACTIVITY,
            inp.max_tenants,
            result_type=list[str],
            start_to_close_timeout=_TIMEOUT,
            retry_policy=_RETRY,
        )
        result = ActivationSweepResult()
        for tenant_id in tenants[: inp.max_tenants]:
            try:
                counts: ActivationSweepCounts = await workflow.execute_activity(
                    SWEEP_TENANT_ACTIVITY,
                    ActivationSweepTenant(tenant_id),
                    result_type=ActivationSweepCounts,
                    start_to_close_timeout=_TIMEOUT,
                    retry_policy=_RETRY,
                )
            except ActivityError:
                result.failed.append(tenant_id)
                continue
            result.tenants += 1
            result.expired += counts.expired
            result.stale += counts.stale
            result.envelopes += counts.envelopes
        return result


WORKFLOWS = [ActivationSweepWorkflow]
