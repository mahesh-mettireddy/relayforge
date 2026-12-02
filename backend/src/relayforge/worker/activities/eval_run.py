"""Evaluation run activity (TASK-28).

The activity receives ids only. It builds the three role-separated stores from injected connection factories:
the run lifecycle on the worker role, grading on the grader role (the only role that reads holdout cases), and
runs each case through the frozen shadow path. It holds no write capability and makes no model call.

Note: the stores are synchronous psycopg and each call is one short transaction. A deployment that wants
the event loop free wraps the stores with `asyncio.to_thread` at composition time.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from temporalio import activity

from relayforge.application.evaluation import EvaluationService
from relayforge.application.evaluation.ports import CaseRunner, GradingStore, RunLifecycle
from relayforge.domain.ids import PrincipalId, TenantContext, TenantId

log = logging.getLogger(__name__)

EVAL_RUN_ACTIVITY = "eval.run_cases"
ACTIVITIES: tuple[str, ...] = (EVAL_RUN_ACTIVITY,)


@dataclass(frozen=True)
class EvalRunInput:
    tenant_id: str
    eval_run_id: str
    request_id: str
    principal_id: str | None = None
    trace_id: str | None = None


class EvalActivities:
    def __init__(self, lifecycle: RunLifecycle, grading: GradingStore, runner: CaseRunner) -> None:
        self._service = EvaluationService(lifecycle, grading, runner)

    @activity.defn(name=EVAL_RUN_ACTIVITY)
    async def run_cases(self, inp: EvalRunInput) -> dict[str, Any]:
        return await self.run(inp)

    async def run(self, inp: EvalRunInput) -> dict[str, Any]:
        ctx = TenantContext(
            TenantId(UUID(inp.tenant_id)),
            PrincipalId(UUID(inp.principal_id)) if inp.principal_id else None,
            inp.request_id,
            inp.trace_id,
        )
        report = await self._service.execute(ctx, UUID(inp.eval_run_id))
        log.info(
            "eval run finished verdict=%s", report["decision_inputs"]["verdict"]
        )  # counts only, no case data
        return report


def eval_activity_functions(a: EvalActivities) -> list[Callable[..., object]]:
    return [a.run_cases]
