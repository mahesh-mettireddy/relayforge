"""Planner activity: build the sanitized context envelope, ask the Pi gateway, settle the call.

Follows AGENT_HARNESS steps S5 to S7 (build context, plan_next_step, settle usage and check dependencies).

Every outcome is a typed `PlannerResult`. The activity never fabricates a proposal and has no fallback model:
`MODEL_UNAVAILABLE` (no provider key, or the integration is absent) is returned as `MODEL_UNAVAILABLE` and the
ledger records unknown usage. Retry policy belongs to the workflow, so nothing is retried in here.

Business failures (budget, privacy, missing mandatory context) are returned, not raised, so Temporal does not
retry a decision that cannot change. Infrastructure errors (database) propagate and Temporal retries them.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from temporalio import activity

from relayforge.application.context import (
    ContextBudgetError,
    ContextBuildError,
    ContextEngine,
    ContextStore,
    MandatoryContextMissing,
    PrivacyBlockedError,
)
from relayforge.application.context.wire import gateway_request
from relayforge.application.ports.core import ModelGateway, PrivacyFilter
from relayforge.application.ports.types import ModelRequest
from relayforge.domain.ids import PrincipalId, RunId, TenantContext, TenantId
from relayforge.domain.values import UsageState

log = logging.getLogger(__name__)

PROPOSAL_DEADLINE_MS = 30_000

# Outcomes. MODEL_UNAVAILABLE and the other gateway failure codes pass through unchanged.
CONTEXT_BUDGET_EXCEEDED = "CONTEXT_BUDGET_EXCEEDED"
PRIVACY_BLOCKED = "PRIVACY_BLOCKED"
CONTEXT_INCOMPLETE = "CONTEXT_INCOMPLETE"
CONTEXT_STALE = "CONTEXT_STALE"
MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"


@dataclass(frozen=True)
class PlannerInput:
    tenant_id: str
    run_id: str
    step_id: str
    request_id: str
    principal_id: str | None = None
    trace_id: str | None = None


@dataclass(frozen=True)
class PlannerResult:
    """`outcome` is one of the constants above or a gateway failure code. No proposal field exists yet: the
    proposal path is TASK-26."""

    outcome: str
    retryable: bool = False
    envelope_id: str | None = None
    model_call_id: str | None = None
    detail: tuple[str, ...] = ()


class PlannerActivities:
    def __init__(
        self,
        store: ContextStore,
        privacy: PrivacyFilter,
        gateway: ModelGateway,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        engine: ContextEngine | None = None,
    ) -> None:
        self._store = store
        self._gateway = gateway
        self._engine = engine or ContextEngine(privacy)
        self._clock = clock

    @activity.defn(name="planner.plan_next")
    async def plan_next(self, inp: PlannerInput) -> PlannerResult:
        return await self.run(inp)

    async def run(self, inp: PlannerInput) -> PlannerResult:
        ctx = TenantContext(
            TenantId(UUID(inp.tenant_id)),
            PrincipalId(UUID(inp.principal_id)) if inp.principal_id else None,
            inp.request_id,
            inp.trace_id,
        )
        run_id, step_id = UUID(inp.run_id), UUID(inp.step_id)
        try:
            sources = await self._store.load_sources(ctx, run_id, step_id)
            built = await self._engine.build(ctx, sources)
        except ContextBudgetError as e:
            return PlannerResult(CONTEXT_BUDGET_EXCEEDED, detail=tuple(f"{i}:{n}" for i, n in e.items))
        except MandatoryContextMissing as e:
            return PlannerResult(CONTEXT_INCOMPLETE, detail=e.missing)
        except PrivacyBlockedError as e:
            return PlannerResult(PRIVACY_BLOCKED, detail=(e.reason,))
        except ContextBuildError as e:
            return PlannerResult(CONTEXT_INCOMPLETE, detail=(str(e),))

        envelope_id = await self._store.persist_envelope(ctx, built)
        body = gateway_request(
            built,
            envelope_id=envelope_id,
            request_id=uuid.uuid4().hex,
            trace_id=inp.trace_id,
            deadline_ms=PROPOSAL_DEADLINE_MS,
        )
        started = self._clock()
        result = await self._gateway.propose(ctx, ModelRequest(RunId(run_id), body, built.max_output_tokens))
        finished = self._clock()
        call_id = await self._store.record_model_call(
            ctx, built, envelope_id, result, started_at=started, finished_at=finished
        )
        if result.usage.input_state is UsageState.ACTUAL and result.usage.input_tokens is not None:
            await self._store.record_actual_input_tokens(ctx, envelope_id, result.usage.input_tokens)

        stale = await self._store.check_stale(ctx, envelope_id)
        if stale.stale:  # the answer, if any, is not authoritative: the workflow rebuilds the context
            return PlannerResult(CONTEXT_STALE, True, str(envelope_id), str(call_id), tuple(stale.changed))
        failure = result.failure
        if failure is None:  # unreachable until TASK-26 parses proposals; never turn it into a guess
            raise ContextBuildError("a proposal reached the planner before the proposal path exists")
        return PlannerResult(failure.code, failure.retryable, str(envelope_id), str(call_id))


def planner_activity_functions(a: PlannerActivities) -> list[Callable[..., object]]:
    return [a.plan_next]
