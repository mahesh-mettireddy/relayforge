"""Transaction scope and narrow stores (PORT-26..38, A2-14, A2-37).

Repositories refuse to run outside a UnitOfWork (DATA-RLS-03). `Repositories` is the handle that a
UnitOfWork yields; it carries the TenantContext of its transaction.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from types import TracebackType
from typing import Literal, Protocol
from uuid import UUID

from relayforge.application.ports.types import (
    AdmissionRequest,
    AdmissionResult,
    ClaimExpectations,
    ClaimResult,
    CommandAcceptance,
    CommandOutcome,
    CommandRequest,
    EntityRevision,
    EventPage,
    IdempotencyState,
    OutboxRow,
    RunSnapshot,
    SecretRef,
    SecretValue,
    TransitionRequest,
    TransitionResult,
    VerificationResult,
    VerifiedValue,
    VerifyRequest,
)
from relayforge.domain.ids import ActionId, RunId, TenantContext
from relayforge.domain.reservation import ReleaseBasis, Reservation
from relayforge.domain.values import BudgetKind, Usage


class Repositories(Protocol):
    """Handle valid only inside one Tx. Tenant is set with is_local = true."""

    @property
    def ctx(self) -> TenantContext: ...


class UnitOfWork(Protocol):  # PORT-26
    async def __aenter__(self) -> Repositories: ...
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...


class DispatchClaimStore(Protocol):  # PORT-27
    async def claim(
        self, uow: Repositories, logical_action_id: ActionId, expected: ClaimExpectations
    ) -> ClaimResult: ...


class ResourceReservationStore(Protocol):  # PORT-28
    async def acquire(self, uow: Repositories, resource_key: str, action_id: ActionId) -> Reservation: ...
    async def release(self, uow: Repositories, resource_key: str, basis: ReleaseBasis) -> None: ...


class BudgetLedger(Protocol):  # PORT-29
    async def reserve(self, uow: Repositories, run_id: RunId, kind: BudgetKind, amount: Decimal) -> bool: ...
    async def settle(self, uow: Repositories, run_id: RunId, kind: BudgetKind, actual: Usage) -> None: ...


class OutboxRelayStore(Protocol):  # PORT-30. rf_relay only, outbox columns only.
    async def claim_batch(self, owner: str, limit: int) -> Sequence[OutboxRow]: ...
    async def acknowledge(self, row_id: UUID, claim_generation: int, note: str | None) -> bool: ...


class IdempotencyStore(Protocol):  # PORT-31
    async def begin(self, uow: Repositories, key: str, request_hash: bytes) -> IdempotencyState: ...


class EntityStore(Protocol):  # PORT-32
    async def update(
        self, uow: Repositories, entity_id: UUID, expected_revision: int, value: VerifiedValue
    ) -> EntityRevision: ...


class CommandInbox(Protocol):  # PORT-33
    async def accept(
        self, uow: Repositories, run_id: RunId, command: CommandRequest
    ) -> CommandAcceptance: ...
    async def apply_pending(self, uow: Repositories, run_id: RunId) -> Sequence[CommandOutcome]: ...


class Verifier(Protocol):  # PORT-34
    async def verify(self, ctx: TenantContext, request: VerifyRequest) -> VerificationResult: ...


class SecretResolver(Protocol):  # PORT-35. Worker only, just in time (INV-11).
    async def resolve(
        self, ctx: TenantContext, ref: SecretRef, *, credential_class: Literal["READ", "WRITE"]
    ) -> SecretValue: ...


class RunAdmission(Protocol):  # PORT-36
    async def admit_run(self, uow: Repositories, request: AdmissionRequest) -> AdmissionResult: ...


class RunTransitions(Protocol):  # PORT-37
    async def apply_transition(
        self,
        uow: Repositories,
        run_id: RunId,
        expected_control_revision: int,
        transition: TransitionRequest,
    ) -> TransitionResult: ...


class RunProjectionReader(Protocol):  # PORT-38
    async def read_snapshot(self, ctx: TenantContext, run_id: RunId) -> RunSnapshot: ...
    async def list_events(
        self, ctx: TenantContext, run_id: RunId, after_sequence: int, limit: int
    ) -> EventPage: ...
