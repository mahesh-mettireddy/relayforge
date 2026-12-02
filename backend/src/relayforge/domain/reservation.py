"""Resource reservation with fencing generation (DATA-T37, DSP-12, A2-10)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from relayforge.domain.errors import ResourceConflict, StateConflict
from relayforge.domain.ids import ActionId, TenantContext, TenantId


class ReservationState(StrEnum):
    HELD = "HELD"
    RELEASED = "RELEASED"
    QUARANTINED = "QUARANTINED"


class ReleaseBasis(StrEnum):
    KNOWN_NOT_SENT = "KNOWN_NOT_SENT"
    VERIFIED_SUCCESS = "VERIFIED_SUCCESS"
    VERIFIED_NO_EFFECT = "VERIFIED_NO_EFFECT"
    AUTHORIZED_RESOLUTION = "AUTHORIZED_RESOLUTION"


_QUARANTINE_RELEASE = frozenset(
    {ReleaseBasis.VERIFIED_SUCCESS, ReleaseBasis.VERIFIED_NO_EFFECT, ReleaseBasis.AUTHORIZED_RESOLUTION}
)


@dataclass(frozen=True)
class Reservation:
    tenant_id: TenantId
    resource_key: str
    generation: int = 0
    state: ReservationState = ReservationState.RELEASED
    holder_action_id: ActionId | None = None
    released_basis: ReleaseBasis | None = ReleaseBasis.KNOWN_NOT_SENT

    def acquire(self, ctx: TenantContext, action_id: ActionId) -> Reservation:
        """From RELEASED only, never by lease expiry. The new generation is the fencing token."""
        ctx.require_tenant(self.tenant_id)
        if self.state is not ReservationState.RELEASED:
            raise ResourceConflict(f"{self.resource_key} is {self.state}")
        return replace(
            self,
            generation=self.generation + 1,
            state=ReservationState.HELD,
            holder_action_id=action_id,
            released_basis=None,
        )

    def quarantine(self) -> Reservation:
        """Lease expiry or an unknown outcome: held, not acquirable, needs reconciliation."""
        if self.state is not ReservationState.HELD:
            raise StateConflict("only a HELD reservation is quarantined")
        return replace(self, state=ReservationState.QUARANTINED)

    def release(self, ctx: TenantContext, basis: ReleaseBasis, *, generation: int) -> Reservation:
        ctx.require_tenant(self.tenant_id)
        if self.state is ReservationState.RELEASED:
            raise StateConflict("already released")
        if generation != self.generation:
            raise ResourceConflict("stale fencing generation")
        if self.state is ReservationState.QUARANTINED and basis not in _QUARANTINE_RELEASE:
            raise StateConflict("a quarantined reservation needs verified or authorized resolution")
        return replace(self, state=ReservationState.RELEASED, holder_action_id=None, released_basis=basis)
