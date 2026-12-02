"""Activation state machine (STM-V) with effective status (INV-15)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from relayforge.domain.errors import ActivationStale
from relayforge.domain.ids import ActivationId, TenantContext, TenantId, check_revision
from relayforge.domain.statemachine import TransitionTable, rule


class ActivationStatus(StrEnum):
    ACTIVE = "ACTIVE"
    STALE = "STALE"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"


class ActivationEvent(StrEnum):
    DEPENDENCY_CHANGED = "dependency_changed"
    REVOKED = "revoked"
    EXPIRED = "expired"


A = ActivationStatus
AE = ActivationEvent

ACTIVATION_TABLE: TransitionTable[ActivationStatus, ActivationEvent] = TransitionTable(
    "activation",
    [
        rule("STM-V-02", [A.ACTIVE], AE.DEPENDENCY_CHANGED, [A.STALE]),
        rule("STM-V-03", [A.ACTIVE, A.STALE], AE.REVOKED, [A.REVOKED]),
        rule("STM-V-04", [A.ACTIVE, A.STALE], AE.EXPIRED, [A.EXPIRED]),
    ],
    [A.REVOKED, A.EXPIRED],
)


@dataclass(frozen=True)
class Activation:
    """STM-V-01 is creation: only a new row with fresh evidence is ever ACTIVE (STM-X-09)."""

    id: ActivationId
    tenant_id: TenantId
    manifest_hash: bytes
    expires_at: datetime
    status: ActivationStatus = ActivationStatus.ACTIVE
    revision: int = 1

    def effective_status(self, now: datetime, recomputed_manifest_hash: bytes) -> ActivationStatus:
        """Stored status, expiry and manifest comparison. Stale or expired blocks dispatch."""
        if self.status in (A.REVOKED, A.EXPIRED):
            return self.status
        if now >= self.expires_at:
            return A.EXPIRED
        if self.status is A.STALE or recomputed_manifest_hash != self.manifest_hash:
            return A.STALE
        return A.ACTIVE

    def require_effective(self, now: datetime, recomputed_manifest_hash: bytes) -> None:
        if self.effective_status(now, recomputed_manifest_hash) is not A.ACTIVE:
            raise ActivationStale("activation is not effective")

    def apply(self, ctx: TenantContext, event: ActivationEvent, *, expected_revision: int) -> Activation:
        ctx.require_tenant(self.tenant_id)
        check_revision(expected_revision, self.revision)
        row = ACTIVATION_TABLE.resolve(self.status, event)
        return replace(self, status=next(iter(row.targets)), revision=self.revision + 1)
