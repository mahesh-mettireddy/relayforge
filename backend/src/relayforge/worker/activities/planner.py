"""Planner activity: build the sanitized context envelope, ask the Pi gateway, settle the call.

Follows AGENT_HARNESS steps S5 to S7 (build context, plan_next_step, settle usage and check dependencies).

Every outcome is a typed `PlannerResult`. The activity never fabricates a proposal and has no fallback model:
`MODEL_UNAVAILABLE` (no provider key, or the integration is absent) is returned as `MODEL_UNAVAILABLE` and the
ledger records unknown usage. Retry policy belongs to the workflow, so nothing is retried in here.

A proposal that the gateway client parsed and bound to this run, step and plan revision becomes one of the
`PROPOSAL_*` outcomes with its `proposal_id`. The body stays out of the result, because activity results enter
workflow history and carry IDs and codes only (REC-W-02). It is a candidate only: validation, policy, approval
and dispatch happen later and are not decided here. A `PROPOSAL_FINISH` is a claim the verifier still checks.

Before the call the envelope's dependency vector is checked against current state (a stale envelope is never
sent) and the call's token budget (estimated input plus the output reserve) is reserved under the stable key
`step:<step id>` (RF-B01). `run.complete_plan` settles that key from provider-reported usage, or at the
reserved amount when usage is unknown. A refused reservation is BUDGET_EXHAUSTED and no call is made.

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
    ContextSources,
    ContextStore,
    MandatoryContextMissing,
    ModelBudget,
    PrivacyBlockedError,
    Reservation,
)
from relayforge.application.context.wire import gateway_request
from relayforge.application.ports.core import ModelGateway, PrivacyFilter
from relayforge.application.ports.types import ModelRequest, ModelResult
from relayforge.domain.ids import PrincipalId, RunId, TenantContext, TenantId
from relayforge.domain.proposal import Clarify, Finish, ProposeAction, Replan
from relayforge.domain.values import UsageState

log = logging.getLogger(__name__)

PROPOSAL_DEADLINE_MS = 30_000

# Outcomes. MODEL_UNAVAILABLE and the other gateway failure codes pass through unchanged.
CONTEXT_BUDGET_EXCEEDED = "CONTEXT_BUDGET_EXCEEDED"
PRIVACY_BLOCKED = "PRIVACY_BLOCKED"
CONTEXT_INCOMPLETE = "CONTEXT_INCOMPLETE"
CONTEXT_STALE = "CONTEXT_STALE"
BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"

# Proposal outcomes. The kind of the parsed proposal selects exactly one of these (AGENT_HARNESS section 6.1).
PROPOSAL_ACTION = "PROPOSAL_ACTION"
PROPOSAL_CLARIFY = "PROPOSAL_CLARIFY"
PROPOSAL_FINISH = "PROPOSAL_FINISH"
PROPOSAL_REPLAN = "PROPOSAL_REPLAN"
_PROPOSAL_OUTCOMES: dict[type, str] = {
    ProposeAction: PROPOSAL_ACTION,
    Clarify: PROPOSAL_CLARIFY,
    Finish: PROPOSAL_FINISH,
    Replan: PROPOSAL_REPLAN,
}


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
    """`outcome` is one of the constants above or a gateway failure code. `proposal_id` is set if and only
    if `outcome` is one of the `PROPOSAL_*` constants (the kind is in the outcome code)."""

    outcome: str
    retryable: bool = False
    envelope_id: str | None = None
    model_call_id: str | None = None
    detail: tuple[str, ...] = ()
    proposal_id: str | None = None


class PlannerActivities:
    def __init__(
        self,
        store: ContextStore,
        privacy: PrivacyFilter,
        gateway: ModelGateway,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        engine: ContextEngine | None = None,
        *,
        budget: ModelBudget,
    ) -> None:
        self._store = store
        self._gateway = gateway
        self._budget = budget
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
        result, _ = await self.plan(ctx, UUID(inp.run_id), UUID(inp.step_id))
        return result

    async def plan(
        self,
        ctx: TenantContext,
        run_id: UUID,
        step_id: UUID,
        augment: Callable[[ContextSources], ContextSources] | None = None,
    ) -> tuple[PlannerResult, ModelResult | None]:
        """The whole S5 to S7 pipeline. `augment` may add advisory content to the loaded sources before the
        build (TASK-55 adds the verified unmatched set as history). Everything after it, privacy filter,
        budget, dependency vector, stale checks and the reservation, is the same for every caller. The model
        result is returned only to trusted callers in this process and never as an activity result."""
        try:
            sources = await self._store.load_sources(ctx, run_id, step_id)
            if augment is not None:
                sources = augment(sources)
            built = await self._engine.build(ctx, sources)
        except ContextBudgetError as e:
            return PlannerResult(CONTEXT_BUDGET_EXCEEDED, detail=tuple(f"{i}:{n}" for i, n in e.items)), None
        except MandatoryContextMissing as e:
            return PlannerResult(CONTEXT_INCOMPLETE, detail=e.missing), None
        except PrivacyBlockedError as e:
            return PlannerResult(PRIVACY_BLOCKED, detail=(e.reason,)), None
        except ContextBuildError as e:
            return PlannerResult(CONTEXT_INCOMPLETE, detail=(str(e),)), None

        envelope_id = await self._store.persist_envelope(ctx, built)
        before = await self._store.check_stale(ctx, envelope_id)
        if before.stale:  # never send an envelope whose sources already moved: rebuild instead
            return PlannerResult(CONTEXT_STALE, True, str(envelope_id), None, tuple(before.changed)), None
        reserved = built.estimated_input_tokens + built.max_output_tokens
        held = await self._budget.reserve_tokens(ctx, run_id, f"step:{step_id}", reserved)
        if held is Reservation.REFUSED:
            return PlannerResult(BUDGET_EXHAUSTED, False, str(envelope_id), None, ("TOKENS",)), None
        if held is Reservation.CHANGED:  # a retry whose context differs from the reserved one
            return PlannerResult(CONTEXT_STALE, True, str(envelope_id), None, ("TOKENS:reservation",)), None
        body = gateway_request(
            built,
            envelope_id=envelope_id,
            request_id=uuid.uuid4().hex,
            trace_id=ctx.trace_id,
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
            changed = tuple(stale.changed)
            return PlannerResult(CONTEXT_STALE, True, str(envelope_id), str(call_id), changed), result
        failure = result.failure
        if failure is None:
            proposal = result.proposal
            outcome = _PROPOSAL_OUTCOMES.get(type(proposal)) if proposal is not None else None
            if (
                proposal is None or outcome is None
            ):  # ModelResult guarantees one of the two. Never turn a gap into a guess
                raise ContextBuildError("the gateway result holds neither a known proposal nor a failure")
            pid = str(proposal.proposal_id)
            return PlannerResult(outcome, False, str(envelope_id), str(call_id), proposal_id=pid), result
        return PlannerResult(failure.code, failure.retryable, str(envelope_id), str(call_id)), result


def planner_activity_functions(a: PlannerActivities) -> list[Callable[..., object]]:
    return [a.plan_next]
