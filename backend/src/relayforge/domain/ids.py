"""Typed identifiers and tenant scoping (PORT-24, INV-18)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NewType
from uuid import UUID, uuid4

from relayforge.domain.errors import RevisionConflict, TenantMismatch

TenantId = NewType("TenantId", UUID)
RunId = NewType("RunId", UUID)
ActionId = NewType("ActionId", UUID)
PrincipalId = NewType("PrincipalId", UUID)
CapabilityId = NewType("CapabilityId", UUID)
ApprovalId = NewType("ApprovalId", UUID)
CommandId = NewType("CommandId", UUID)
ConnectorRevisionId = NewType("ConnectorRevisionId", UUID)
ActivationId = NewType("ActivationId", UUID)


def new_id() -> UUID:
    """Random UUIDv4. Callers wrap it in the NewType they need. Not for workflow code."""
    return uuid4()


@dataclass(frozen=True)
class TenantContext:
    """Built only from verified identity and workspace, never from a request body."""

    tenant_id: TenantId
    principal_id: PrincipalId | None
    request_id: str
    trace_id: str | None = None

    def require_tenant(self, tenant_id: UUID) -> None:
        """Raise TenantMismatch (mapped to NOT_FOUND) when a row belongs to another tenant."""
        if tenant_id != self.tenant_id:
            raise TenantMismatch("resource not found")


def check_revision(expected: int, actual: int) -> None:
    """Compare-and-set guard on a row revision (INV-08)."""
    if expected != actual:
        raise RevisionConflict(f"expected revision {expected}, found {actual}")
