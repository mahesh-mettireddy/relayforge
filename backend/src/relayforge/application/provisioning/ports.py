"""Port of the provisioning service."""
from typing import Protocol

from relayforge.application.provisioning.model import MemberPlan, MemberResult


class ProvisioningRepository(Protocol):
    def ensure_member(self, plan: MemberPlan) -> MemberResult:
        """Create what is missing, atomically and idempotently, and audit each created row.

        Raises ProvisioningRefused for a workspace that was not created by provisioning, a revoked principal,
        or a role that conflicts with another role of the same principal (SEC-27).
        """
        ...
