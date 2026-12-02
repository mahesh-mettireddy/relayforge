"""PostgreSQL implementation of the ApprovalStore port (PORT-08, LLD section 4)."""

from relayforge.infrastructure.approvals.repository import PgApprovalStore

__all__ = ["PgApprovalStore"]
