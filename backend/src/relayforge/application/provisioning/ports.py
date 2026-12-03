"""Port of the provisioning service."""
from collections.abc import Mapping
from typing import Protocol
from uuid import UUID

from relayforge.application.provisioning.model import MemberPlan, MemberResult


class ProvisioningRepository(Protocol):
    def ensure_member(self, plan: MemberPlan) -> MemberResult:
        """Create what is missing, atomically and idempotently, and audit each created row.

        Raises ProvisioningRefused for a workspace that was not created by provisioning, a revoked principal,
        or a role that conflicts with another role of the same principal (SEC-27).
        """
        ...


class DemoSteps(Protocol):
    def register_connector(self, tenant_id: UUID, engineer_principal_id: UUID) -> Mapping[str, object]:
        """Register the demo SQL connector and request its validation through the supported application
        commands (API-011, API-013), as the integration engineer. Idempotent: a rerun replays the stored
        responses. Returns IDs and states only."""
        ...
