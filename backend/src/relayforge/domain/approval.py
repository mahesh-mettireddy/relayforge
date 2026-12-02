"""Approval state machine (LLD section 4, STM-P-01..10) and effective status (STM-G-05)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from relayforge.domain.errors import (
    ApprovalExpired,
    ApprovalNotPending,
    ApprovalStale,
    SelfApproval,
    StateConflict,
)
from relayforge.domain.ids import ActionId, ApprovalId, PrincipalId, TenantContext, TenantId, check_revision
from relayforge.domain.statemachine import TransitionTable, rule


class ApprovalStatus(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"
    CONSUMED = "CONSUMED"


class ApprovalEvent(StrEnum):
    APPROVAL_REQUESTED = "approval_requested"
    DECISION_APPROVE = "decision_approve"
    DECISION_REJECT = "decision_reject"
    EXPIRED = "expired"
    REVOKED = "revoked"
    CONSUMED = "consumed"
    DEPENDENCY_INVALIDATED = "dependency_invalidated"
    REVOKED_AFTER_CONSUME = "revoked_after_consume"
    REUSE_FOR_RETRY = "reuse_for_retry"
    EXPIRED_AFTER_CONSUME = "expired_after_consume"


S = ApprovalStatus
E = ApprovalEvent
TERMINAL = frozenset({S.REJECTED, S.EXPIRED, S.REVOKED})

APPROVAL_TABLE: TransitionTable[ApprovalStatus, ApprovalEvent] = TransitionTable(
    "approval",
    [
        rule("STM-P-02", [S.PENDING], E.DECISION_APPROVE, [S.APPROVED]),
        rule("STM-P-03", [S.PENDING], E.DECISION_REJECT, [S.REJECTED]),
        rule("STM-P-04", [S.PENDING, S.APPROVED], E.EXPIRED, [S.EXPIRED]),
        rule("STM-P-05", [S.PENDING, S.APPROVED], E.REVOKED, [S.REVOKED]),
        rule("STM-P-06", [S.APPROVED], E.CONSUMED, [S.CONSUMED]),
        rule("STM-P-07", [S.PENDING, S.APPROVED], E.DEPENDENCY_INVALIDATED, [S.REVOKED]),
        rule("STM-P-08", [S.CONSUMED], E.REVOKED_AFTER_CONSUME, [S.REVOKED]),
        rule("STM-P-09", [S.CONSUMED], E.REUSE_FOR_RETRY, [S.CONSUMED]),
        rule("STM-P-10", [S.CONSUMED], E.EXPIRED_AFTER_CONSUME, [S.EXPIRED]),
    ],
    TERMINAL,
)


@dataclass(frozen=True)
class Approval:
    id: ApprovalId
    tenant_id: TenantId
    action_id: ActionId
    maker: PrincipalId
    action_hash: bytes
    dependency_vector_hash: bytes
    expires_at: datetime
    status: ApprovalStatus = ApprovalStatus.PENDING
    revision: int = 1
    consumed_logical_action_id: ActionId | None = None
    reason_code: str | None = None

    @staticmethod
    def request(
        ctx: TenantContext,
        id: ApprovalId,
        action_id: ActionId,
        maker: PrincipalId,
        action_hash: bytes,
        dependency_vector_hash: bytes,
        expires_at: datetime,
        now: datetime,
    ) -> Approval:
        """STM-P-01. Reviewable fields are bound at creation and never change."""
        if len(action_hash) != 32 or len(dependency_vector_hash) != 32:
            raise ValueError("hashes are 32 bytes")
        if expires_at <= now:
            raise ValueError("expires_at must be in the future")
        return Approval(id, ctx.tenant_id, action_id, maker, action_hash, dependency_vector_hash, expires_at)

    def effective_status(self, now: datetime, current_dependency_hash: bytes) -> ApprovalStatus:
        """STM-G-05: stored status combined with expiry and dependency currency, at the time of use."""
        if self.status in (S.PENDING, S.APPROVED):
            if now >= self.expires_at:
                return S.EXPIRED
            if current_dependency_hash != self.dependency_vector_hash:
                return S.REVOKED
        if self.status is S.CONSUMED:
            if now >= self.expires_at:
                return S.EXPIRED
            if current_dependency_hash != self.dependency_vector_hash:
                return S.REVOKED
        return self.status

    def _next(self, event: ApprovalEvent, **changes: object) -> Approval:
        row = APPROVAL_TABLE.resolve(self.status, event)
        return replace(self, status=next(iter(row.targets)), revision=self.revision + 1, **changes)  # type: ignore[arg-type]

    def decide(
        self,
        ctx: TenantContext,
        *,
        reviewer: PrincipalId,
        approve: bool,
        expected_revision: int,
        action_hash: bytes,
        now: datetime,
        current_dependency_hash: bytes,
        reason: str | None = None,
    ) -> Approval:
        """STM-P-02 and STM-P-03."""
        ctx.require_tenant(self.tenant_id)
        if self.status is not S.PENDING:
            raise ApprovalNotPending(f"approval is {self.status}")
        check_revision(expected_revision, self.revision)
        if reviewer == self.maker:
            raise SelfApproval("maker cannot decide their own action")
        if action_hash != self.action_hash:
            raise ApprovalStale("hash differs from the bound action hash")
        if now >= self.expires_at:
            raise ApprovalExpired("approval expired")
        if current_dependency_hash != self.dependency_vector_hash:
            raise ApprovalStale("dependency vector changed")
        if approve:
            return self._next(E.DECISION_APPROVE)
        if not reason:
            raise ValueError("a reject reason is required")
        return self._next(E.DECISION_REJECT, reason_code=reason)

    def expire(self, now: datetime) -> Approval:
        """STM-P-04 for PENDING and APPROVED, STM-P-10 for CONSUMED."""
        if now < self.expires_at:
            raise StateConflict("not yet expired")
        if self.status is S.CONSUMED:
            return self._next(E.EXPIRED_AFTER_CONSUME, reason_code="APPROVAL_EXPIRED")
        return self._next(E.EXPIRED, reason_code="APPROVAL_EXPIRED")

    def revoke(self, ctx: TenantContext, *, expected_revision: int, reason: str) -> Approval:
        """STM-P-05 and STM-P-08. Does not stop an in-flight dispatch."""
        ctx.require_tenant(self.tenant_id)
        check_revision(expected_revision, self.revision)
        if not reason:
            raise ValueError("a revoke reason is required")
        if self.status is S.CONSUMED:
            return self._next(E.REVOKED_AFTER_CONSUME, reason_code=reason)
        return self._next(E.REVOKED, reason_code=reason)

    def invalidate(self) -> Approval:
        """STM-P-07 (PENDING, APPROVED) or STM-P-08 (CONSUMED). Actor is the system."""
        if self.status is S.CONSUMED:
            return self._next(E.REVOKED_AFTER_CONSUME, reason_code="DEPENDENCY_CHANGED")
        return self._next(E.DEPENDENCY_INVALIDATED, reason_code="DEPENDENCY_CHANGED")

    def consume(
        self,
        ctx: TenantContext,
        *,
        logical_action_id: ActionId,
        action_hash: bytes,
        expected_revision: int,
        now: datetime,
        current_dependency_hash: bytes,
    ) -> Approval:
        """STM-P-06, inside the DSP-03 Tx. One logical action only."""
        ctx.require_tenant(self.tenant_id)
        check_revision(expected_revision, self.revision)
        if self.status is not S.APPROVED or self.consumed_logical_action_id is not None:
            raise ApprovalNotPending(f"approval is {self.status}")
        if action_hash != self.action_hash or logical_action_id != self.action_id:
            raise ApprovalStale("hash or action differs from the approval binding")
        if now >= self.expires_at:
            raise ApprovalExpired("approval expired")
        if current_dependency_hash != self.dependency_vector_hash:
            raise ApprovalStale("dependency vector changed")
        return self._next(E.CONSUMED, consumed_logical_action_id=logical_action_id)

    def can_reuse_for_retry(
        self,
        *,
        logical_action_id: ActionId,
        action_hash: bytes,
        now: datetime,
        current_dependency_hash: bytes,
    ) -> bool:
        """STM-P-09: same logical action, same hash, not revoked, not expired, vector current."""
        return (
            self.status is S.CONSUMED
            and self.consumed_logical_action_id == logical_action_id
            and self.action_hash == action_hash
            and self.effective_status(now, current_dependency_hash) is S.CONSUMED
        )
