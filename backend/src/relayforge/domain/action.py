"""Action state machine (LLD section 3, STM-A-01..17)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from relayforge.domain.errors import ApprovalStale, ModeForbidsWrite, StateConflict
from relayforge.domain.ids import ActionId, RunId, TenantContext, TenantId, check_revision
from relayforge.domain.run import RunStatus
from relayforge.domain.statemachine import TransitionTable, rule
from relayforge.domain.values import EffectClass, IdempotencySupport, RunMode


class ActionStatus(StrEnum):
    PROPOSED = "PROPOSED"
    VALIDATED = "VALIDATED"
    DENIED = "DENIED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    AUTHORIZED = "AUTHORIZED"
    INTENT_RECORDED = "INTENT_RECORDED"
    DISPATCHING = "DISPATCHING"
    OUTCOME_UNKNOWN = "OUTCOME_UNKNOWN"
    VERIFIED_SUCCESS = "VERIFIED_SUCCESS"
    VERIFIED_NO_EFFECT = "VERIFIED_NO_EFFECT"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class ActionEvent(StrEnum):
    VALIDATED = "validated"
    REJECTED_AT_VALIDATION = "rejected_at_validation"
    POLICY_DENY = "policy_deny"
    APPROVAL_REQUIRED = "approval_required"
    POLICY_ALLOW = "policy_allow"
    APPROVAL_APPROVED = "approval_approved"
    APPROVAL_UNUSABLE = "approval_unusable"
    INTENT_PERSIST = "intent_persist"
    AUTHORIZATION_LOST = "authorization_lost"
    DISPATCH_CLAIMED = "dispatch_claimed"
    OUTCOME_UNKNOWN = "outcome_unknown"
    VERIFIED = "verified"
    DEFINITIVE_FAILURE = "definitive_failure"
    AUTHORIZATION_LOST_PRE_CLAIM = "authorization_lost_pre_claim"
    RECONCILED = "reconciled"
    CANCEL_BEFORE_CLAIM = "cancel_before_claim"


S = ActionStatus
E = ActionEvent
TERMINAL = frozenset({S.DENIED, S.VERIFIED_SUCCESS, S.VERIFIED_NO_EFFECT, S.FAILED, S.CANCELLED})
# STM-G-04: a claimed INTENT_RECORDED is also unresolved, tracked by `claimed`.
UNRESOLVED = frozenset({S.DISPATCHING, S.OUTCOME_UNKNOWN})

ACTION_TABLE: TransitionTable[ActionStatus, ActionEvent] = TransitionTable(
    "action",
    [
        rule("STM-A-02", [S.PROPOSED], E.VALIDATED, [S.VALIDATED]),
        rule("STM-A-03", [S.PROPOSED], E.REJECTED_AT_VALIDATION, [S.DENIED]),
        rule("STM-A-04", [S.VALIDATED], E.POLICY_DENY, [S.DENIED]),
        rule("STM-A-05", [S.VALIDATED], E.APPROVAL_REQUIRED, [S.AWAITING_APPROVAL]),
        rule("STM-A-06", [S.VALIDATED], E.POLICY_ALLOW, [S.AUTHORIZED]),
        rule("STM-A-07", [S.AWAITING_APPROVAL], E.APPROVAL_APPROVED, [S.AUTHORIZED]),
        rule("STM-A-08", [S.AWAITING_APPROVAL], E.APPROVAL_UNUSABLE, [S.DENIED]),
        rule("STM-A-09", [S.AUTHORIZED], E.INTENT_PERSIST, [S.INTENT_RECORDED]),
        rule("STM-A-10", [S.AUTHORIZED], E.AUTHORIZATION_LOST, [S.DENIED]),
        rule("STM-A-11", [S.INTENT_RECORDED], E.DISPATCH_CLAIMED, [S.DISPATCHING]),
        rule("STM-A-12", [S.DISPATCHING], E.OUTCOME_UNKNOWN, [S.OUTCOME_UNKNOWN]),
        rule("STM-A-13", [S.DISPATCHING], E.VERIFIED, [S.VERIFIED_SUCCESS, S.VERIFIED_NO_EFFECT]),
        rule("STM-A-14", [S.DISPATCHING], E.DEFINITIVE_FAILURE, [S.INTENT_RECORDED, S.FAILED]),
        rule("STM-A-15", [S.INTENT_RECORDED], E.AUTHORIZATION_LOST_PRE_CLAIM, [S.DENIED]),
        rule(
            "STM-A-16",
            [S.OUTCOME_UNKNOWN],
            E.RECONCILED,
            [S.VERIFIED_SUCCESS, S.VERIFIED_NO_EFFECT, S.FAILED],
        ),
        rule(
            "STM-A-17",
            [S.PROPOSED, S.VALIDATED, S.AWAITING_APPROVAL, S.AUTHORIZED, S.INTENT_RECORDED],
            E.CANCEL_BEFORE_CLAIM,
            [S.CANCELLED],
        ),
    ],
    TERMINAL,
)


@dataclass(frozen=True)
class Action:
    """Action projection. STM-A-01 (creation) is `Action.propose`."""

    id: ActionId
    tenant_id: TenantId
    run_id: RunId
    mode: RunMode
    effect_class: EffectClass
    idempotency_support: IdempotencySupport
    status: ActionStatus = ActionStatus.PROPOSED
    revision: int = 1
    attempt_count: int = 0

    @staticmethod
    def propose(
        ctx: TenantContext,
        id: ActionId,
        run_id: RunId,
        mode: RunMode,
        effect_class: EffectClass,
        idempotency_support: IdempotencySupport,
    ) -> Action:
        return Action(id, ctx.tenant_id, run_id, mode, effect_class, idempotency_support)

    def is_terminal(self) -> bool:
        return self.status in TERMINAL

    def apply(
        self,
        ctx: TenantContext,
        event: ActionEvent,
        *,
        expected_revision: int,
        to: ActionStatus | None = None,
        run_status: RunStatus | None = None,
        run_pause_requested: bool = False,
        approval_required: bool = False,
        approval_effective_ok: bool = True,
        claimed: bool = False,
    ) -> Action:
        ctx.require_tenant(self.tenant_id)
        check_revision(expected_revision, self.revision)
        if event is ActionEvent.CANCEL_BEFORE_CLAIM and (claimed or self.status in UNRESOLVED):
            raise StateConflict("a claimed action cannot be cancelled before claim")
        row = ACTION_TABLE.resolve(self.status, event, to)
        target = to if to is not None else next(iter(row.targets))
        if event in (ActionEvent.INTENT_PERSIST, ActionEvent.DISPATCH_CLAIMED):
            # STM-G-06 / STM-X-12: shadow and dry_run never reach a write intent.
            if self.mode is not RunMode.LIVE and self.effect_class is EffectClass.WRITE:
                raise ModeForbidsWrite("shadow and dry_run runs cannot claim a write capability")
            # STM-X-03: new claims need EXECUTING and no pause request.
            if run_status is not RunStatus.EXECUTING or run_pause_requested:
                raise StateConflict("run is not dispatchable")
        if event is ActionEvent.DISPATCH_CLAIMED and approval_required and not approval_effective_ok:
            raise ApprovalStale("STM-X-02: approval is not effective")
        if event is ActionEvent.APPROVAL_APPROVED and not approval_effective_ok:
            raise ApprovalStale("approval is not effective")
        return replace(
            self,
            status=target,
            revision=self.revision + 1,
            attempt_count=self.attempt_count + (1 if event is ActionEvent.DISPATCH_CLAIMED else 0),
        )
