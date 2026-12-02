"""Adapter ports (PORT-10, PORT-11, PORT-17..20). An adapter implements only what it supports (PORT-23)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol
from uuid import UUID

from relayforge.application.ports.types import (
    ConnectorValidationRequest,
    DispatchResult,
    HealthResult,
    ReadCall,
    ReadResult,
    ReconcileLookup,
    ReconcileResult,
    ValidationOutcome,
    ValidationReport,
    WriteCall,
    WriteGuarantees,
)
from relayforge.domain.descriptor import AdapterDescriptor
from relayforge.domain.ids import TenantContext


class ReadAdapter(Protocol):  # PORT-10
    async def validate_input(self, call: ReadCall) -> ValidationOutcome: ...
    async def read(self, ctx: TenantContext, call: ReadCall) -> ReadResult: ...


class WriteAdapter(Protocol):  # PORT-11
    def guarantees(self) -> WriteGuarantees: ...
    async def validate(self, call: WriteCall) -> ValidationOutcome: ...
    async def dispatch(self, ctx: TenantContext, call: WriteCall) -> DispatchResult: ...


class DiscoveryPort(Protocol):  # PORT-17
    async def list_descriptors(
        self, ctx: TenantContext, connector_revision_id: UUID
    ) -> Sequence[AdapterDescriptor]: ...


class ValidationPort(Protocol):  # PORT-18
    async def validate(self, ctx: TenantContext, request: ConnectorValidationRequest) -> ValidationReport: ...


class HealthPort(Protocol):  # PORT-19
    async def probe(self, ctx: TenantContext, connector_revision_id: UUID) -> HealthResult: ...


class ReconcilePort(Protocol):  # PORT-20
    async def lookup(self, ctx: TenantContext, request: ReconcileLookup) -> ReconcileResult: ...
