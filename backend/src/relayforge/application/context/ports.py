"""Persistence port of the context engine. The PostgreSQL implementation lives in infrastructure/context."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from relayforge.application.context.model import BuiltContext, ContextSources
from relayforge.application.ports.types import ModelResult
from relayforge.domain.ids import TenantContext


@dataclass(frozen=True)
class StaleReport:
    """Result of comparing an envelope's dependency vector with the current authoritative versions."""

    stale: bool
    changed: Sequence[str]  # "<dep_type>:<dep_id>" of every entry that moved


class ContextStore(Protocol):
    async def load_sources(self, ctx: TenantContext, run_id: UUID, step_id: UUID) -> ContextSources: ...

    async def persist_envelope(self, ctx: TenantContext, built: BuiltContext) -> UUID: ...

    async def check_stale(self, ctx: TenantContext, envelope_id: UUID) -> StaleReport:
        """Compare synchronously against current state. Marks the envelope invalidated when stale."""
        ...

    async def record_actual_input_tokens(self, ctx: TenantContext, envelope_id: UUID, tokens: int) -> None:
        """Only for a count that a real provider reported."""
        ...

    async def record_model_call(
        self,
        ctx: TenantContext,
        built: BuiltContext,
        envelope_id: UUID,
        result: ModelResult,
        *,
        started_at: datetime,
        finished_at: datetime,
    ) -> UUID:
        """Insert the ledger row of one gateway call. Unknown usage stays unknown (never zero)."""
        ...


class Reservation(StrEnum):
    RESERVED = "RESERVED"  # held now, or already held under the same key and amount (a retried activity)
    REFUSED = "REFUSED"  # the run budget cannot cover it, or no budget row exists (fail closed)
    CHANGED = "CHANGED"  # the key is held with another amount: the context changed since it was reserved


class ModelBudget(Protocol):
    """Reserves the token budget of one model call before the call (DSP-13, RF-B01).

    `key` is the stable logical key of the call (`step:<step id>`), so a retried activity reserves once.
    The settlement replaces the reservation by provider-reported usage, or charges the reserved amount when
    usage is unknown. That happens when the planning round completes, not here."""

    async def reserve_tokens(
        self, ctx: TenantContext, run_id: UUID, key: str, amount: int
    ) -> Reservation: ...

    async def settle_tokens(self, ctx: TenantContext, run_id: UUID, key: str, actual: int | None) -> None:
        """Settle `key` once, for a caller that has no planning round to settle it (TASK-55). `actual` None
        means the provider did not report usage: the reserved amount is charged, never zero."""
        ...
