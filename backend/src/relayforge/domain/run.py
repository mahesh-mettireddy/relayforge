"""Run state machine (LLD section 2, STM-R-01..34) and the run aggregate."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum

from relayforge.domain.errors import InvalidTransition, RunTerminal, StateConflict
from relayforge.domain.ids import RunId, TenantContext, TenantId, check_revision
from relayforge.domain.statemachine import TransitionTable, rule
from relayforge.domain.values import ResolutionBasis, RunMode


class RunStatus(StrEnum):
    CREATED = "CREATED"
    QUEUED = "QUEUED"
    PLANNING = "PLANNING"
    VALIDATING = "VALIDATING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    RETRY_WAIT = "RETRY_WAIT"
    PAUSING = "PAUSING"
    PAUSED = "PAUSED"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    NEEDS_RECONCILIATION = "NEEDS_RECONCILIATION"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    DENIED = "DENIED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class RunEvent(StrEnum):
    ADMISSION_COMMITTED = "admission_committed"
    WORKFLOW_STARTED = "workflow_started"
    PROPOSAL_VALID = "proposal_valid"
    PROPOSAL_FINISH = "proposal_finish"
    PROPOSAL_CLARIFY = "proposal_clarify"
    PROPOSAL_REPLAN = "proposal_replan"
    PROPOSAL_REPAIR = "proposal_repair"
    HARD_DENY = "hard_deny"
    REPAIR_EXHAUSTED = "repair_exhausted"
    BUDGET_EXHAUSTED = "budget_exhausted"
    APPROVAL_REQUIRED = "approval_required"
    POLICY_ALLOWS = "policy_allows"
    REVALIDATED_AWAITING_APPROVAL = "revalidated_awaiting_approval"
    REVALIDATED_EXISTING_ACTION = "revalidated_existing_action"
    APPROVAL_DECIDED_APPROVE = "approval_decided_approve"
    APPROVAL_DECIDED_REJECT = "approval_decided_reject"
    APPROVAL_REVOKED = "approval_revoked"
    APPROVAL_EXPIRED = "approval_expired"
    APPROVAL_UNUSABLE_REPLAN = "approval_unusable_replan"
    ADAPTER_RESULT = "adapter_result"
    TRANSIENT_FAILURE = "transient_failure"
    UNCERTAIN_EFFECT = "uncertain_effect"
    RETRY_TIMER_FIRED = "retry_timer_fired"
    STEP_VERIFIED_MORE_WORK = "step_verified_more_work"
    ALL_OUTCOMES_VERIFIED = "all_outcomes_verified"
    VERIFICATION_DISCREPANCY = "verification_discrepancy"
    RECONCILED_VERIFIED = "reconciled_verified"
    RECONCILED_RESOLUTION = "reconciled_resolution"
    COMMAND_PAUSE_APPLIED = "command_pause_applied"
    SAFE_BOUNDARY_REACHED = "safe_boundary_reached"
    UNKNOWN_EFFECT_FOUND = "unknown_effect_found"
    COMMAND_CANCEL_APPLIED = "command_cancel_applied"
    PENDING_EFFECTS_RESOLVED = "pending_effects_resolved"
    EFFECT_UNRESOLVED = "effect_unresolved"
    UNRECOVERABLE_ERROR = "unrecoverable_error"
    RESUME_APPLIED = "resume_applied"
    RUN_DEADLINE_ELAPSED = "run_deadline_elapsed"


S = RunStatus
E = RunEvent
TERMINAL = frozenset({S.COMPLETED, S.FAILED, S.DENIED, S.CANCELLED, S.EXPIRED})
NONTERMINAL = frozenset(S) - TERMINAL
_PAUSE_EXCLUDED = {S.CANCEL_REQUESTED, S.PAUSING, S.PAUSED, S.NEEDS_RECONCILIATION}

RUN_TABLE: TransitionTable[RunStatus, RunEvent] = TransitionTable(
    "run",
    [
        rule("STM-R-01", [S.CREATED], E.ADMISSION_COMMITTED, [S.QUEUED]),
        rule("STM-R-02", [S.QUEUED], E.WORKFLOW_STARTED, [S.PLANNING]),
        rule("STM-R-03", [S.PLANNING], E.PROPOSAL_VALID, [S.VALIDATING]),
        rule("STM-R-04", [S.PLANNING], E.PROPOSAL_FINISH, [S.VERIFYING]),
        rule("STM-R-05", [S.PLANNING], E.PROPOSAL_CLARIFY, [S.PAUSING]),
        rule("STM-R-06", [S.PLANNING], E.PROPOSAL_REPLAN, [S.PLANNING]),
        rule("STM-R-07", [S.VALIDATING], E.PROPOSAL_REPAIR, [S.PLANNING]),
        rule("STM-R-08", [S.VALIDATING], E.HARD_DENY, [S.DENIED]),
        rule("STM-R-09a", [S.VALIDATING], E.REPAIR_EXHAUSTED, [S.FAILED]),
        rule("STM-R-09b", [S.VALIDATING], E.BUDGET_EXHAUSTED, [S.FAILED]),
        rule("STM-R-10", [S.VALIDATING], E.APPROVAL_REQUIRED, [S.AWAITING_APPROVAL]),
        rule("STM-R-11", [S.VALIDATING], E.POLICY_ALLOWS, [S.EXECUTING]),
        rule("STM-R-10b", [S.VALIDATING], E.REVALIDATED_AWAITING_APPROVAL, [S.AWAITING_APPROVAL]),
        rule("STM-R-11b", [S.VALIDATING], E.REVALIDATED_EXISTING_ACTION, [S.EXECUTING]),
        rule("STM-R-12", [S.AWAITING_APPROVAL], E.APPROVAL_DECIDED_APPROVE, [S.EXECUTING]),
        rule("STM-R-13a", [S.AWAITING_APPROVAL], E.APPROVAL_DECIDED_REJECT, [S.DENIED]),
        rule("STM-R-13b", [S.AWAITING_APPROVAL], E.APPROVAL_REVOKED, [S.DENIED]),
        rule("STM-R-14", [S.AWAITING_APPROVAL], E.APPROVAL_EXPIRED, [S.EXPIRED]),
        rule("STM-R-15", [S.AWAITING_APPROVAL], E.APPROVAL_UNUSABLE_REPLAN, [S.PLANNING]),
        rule("STM-R-16", [S.EXECUTING], E.ADAPTER_RESULT, [S.VERIFYING]),
        rule("STM-R-17", [S.EXECUTING], E.TRANSIENT_FAILURE, [S.RETRY_WAIT]),
        rule("STM-R-18", [S.EXECUTING], E.UNCERTAIN_EFFECT, [S.NEEDS_RECONCILIATION]),
        rule("STM-R-19", [S.RETRY_WAIT], E.RETRY_TIMER_FIRED, [S.VALIDATING]),
        rule("STM-R-20", [S.VERIFYING], E.STEP_VERIFIED_MORE_WORK, [S.PLANNING]),
        rule("STM-R-21", [S.VERIFYING], E.ALL_OUTCOMES_VERIFIED, [S.COMPLETED]),
        rule("STM-R-22", [S.VERIFYING], E.VERIFICATION_DISCREPANCY, [S.NEEDS_RECONCILIATION]),
        rule("STM-R-23", [S.NEEDS_RECONCILIATION], E.RECONCILED_VERIFIED, [S.VERIFYING]),
        rule(
            "STM-R-24", [S.NEEDS_RECONCILIATION], E.RECONCILED_RESOLUTION, [S.PLANNING, S.FAILED, S.CANCELLED]
        ),
        rule("STM-R-25", NONTERMINAL - _PAUSE_EXCLUDED, E.COMMAND_PAUSE_APPLIED, [S.PAUSING]),
        rule("STM-R-26", [S.PAUSING], E.SAFE_BOUNDARY_REACHED, [S.PAUSED]),
        rule("STM-R-27", [S.NEEDS_RECONCILIATION], E.COMMAND_PAUSE_APPLIED, [S.NEEDS_RECONCILIATION]),
        rule("STM-R-28", [S.PAUSING], E.UNKNOWN_EFFECT_FOUND, [S.NEEDS_RECONCILIATION]),
        rule("STM-R-29", NONTERMINAL, E.COMMAND_CANCEL_APPLIED, [S.CANCEL_REQUESTED]),
        rule("STM-R-30", [S.CANCEL_REQUESTED], E.PENDING_EFFECTS_RESOLVED, [S.CANCELLED]),
        rule("STM-R-31", [S.CANCEL_REQUESTED], E.EFFECT_UNRESOLVED, [S.NEEDS_RECONCILIATION]),
        rule("STM-R-32", NONTERMINAL, E.UNRECOVERABLE_ERROR, [S.FAILED]),
        rule("STM-R-33", [S.PAUSED], E.RESUME_APPLIED, [S.PLANNING, S.VALIDATING]),
        rule("STM-R-34", NONTERMINAL - {S.CREATED}, E.RUN_DEADLINE_ELAPSED, [S.EXPIRED]),
    ],
    TERMINAL,
    RunTerminal,
)


@dataclass(frozen=True)
class Run:
    """Run projection. `control_revision` is the CAS value (D-A20)."""

    id: RunId
    tenant_id: TenantId
    mode: RunMode
    status: RunStatus = RunStatus.CREATED
    control_revision: int = 1
    pause_requested: bool = False
    cancel_requested: bool = False
    unresolved_effect_count: int = 0

    def is_terminal(self) -> bool:
        return self.status in TERMINAL

    def can_dispatch(self) -> bool:
        """STM-X-03: a new claim needs EXECUTING and no pause request."""
        return self.status is RunStatus.EXECUTING and not self.pause_requested

    def apply(
        self,
        ctx: TenantContext,
        event: RunEvent,
        *,
        expected_control_revision: int,
        to: RunStatus | None = None,
        resolution_bases: Sequence[ResolutionBasis] = (),
    ) -> Run:
        """Apply one event. Returns the new run, or raises and changes nothing."""
        ctx.require_tenant(self.tenant_id)
        check_revision(expected_control_revision, self.control_revision)
        row = RUN_TABLE.resolve(self.status, event, to)
        target = to if to is not None else next(iter(row.targets))

        if target in TERMINAL and self.unresolved_effect_count > 0:
            raise StateConflict("STM-G-04: unresolved external effect blocks a terminal status")
        if event is RunEvent.ALL_OUTCOMES_VERIFIED and any(
            b is not ResolutionBasis.VERIFIED for b in resolution_bases
        ):
            raise StateConflict("D-A23: manual attestation never completes a run")
        if event is RunEvent.RECONCILED_RESOLUTION and self.cancel_requested and target is S.PLANNING:
            raise InvalidTransition("STM-R-24: cancel pending, only CANCELLED or FAILED")
        if event is RunEvent.RESUME_APPLIED and self.cancel_requested:
            raise InvalidTransition("cancel dominates resume")
        if event is RunEvent.COMMAND_PAUSE_APPLIED and self.cancel_requested:
            raise InvalidTransition("CANCEL_IN_PROGRESS")

        pause = self.pause_requested
        if event in (E.COMMAND_PAUSE_APPLIED, E.PROPOSAL_CLARIFY):
            pause = True
        elif event is E.RESUME_APPLIED:
            pause = False
        cancel = self.cancel_requested or event is E.COMMAND_CANCEL_APPLIED
        changed = target is not self.status
        return replace(
            self,
            status=target,
            pause_requested=pause,
            cancel_requested=cancel,
            control_revision=self.control_revision + (1 if changed or event in _CONTROL_EVENTS else 0),
        )

    def with_unresolved_effects(self, count: int) -> Run:
        """Set the projection from the action rows (STM-G-04). Does not change control_revision."""
        if count < 0:
            raise ValueError("count must be non-negative")
        return replace(self, unresolved_effect_count=count)


_CONTROL_EVENTS = frozenset({E.PROPOSAL_REPLAN, E.COMMAND_PAUSE_APPLIED})
