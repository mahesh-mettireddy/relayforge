"""Persistence port of the context engine. The PostgreSQL implementation lives in infrastructure/context."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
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
