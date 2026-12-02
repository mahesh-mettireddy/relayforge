"""DTOs of the administration routes: memberships and workspace settings (API-110..112, API-115, API-116).

A membership names a principal and a role label. It grants nothing by itself (SEC-11): permissions are grants.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import ConfigDict, Field, model_validator
from pydantic.json_schema import SkipJsonSchema

from relayforge.api.schemas import BudgetKind, Decimal_, PrincipalRef, Strict

RoleKey = Annotated[str, Field(min_length=1, max_length=100)]
RetentionClass = Literal["config", "business", "evidence", "audit", "operational", "ephemeral", "artifact"]
NonNegative = Annotated[int, Field(ge=0)]


class Membership(Strict):
    id: UUID
    principal: PrincipalRef
    role_key: RoleKey
    status: Literal["ACTIVE", "REVOKED"]
    granted_by: UUID
    revoked_by: UUID | None
    revoked_at: datetime | None
    reason: Annotated[str, Field(max_length=2000)] | None
    created_at: datetime
    updated_at: datetime
    revision: Annotated[int, Field(ge=1)]


class ExternalPrincipalRef(Strict):
    issuer: Annotated[str, Field(min_length=1, max_length=500)]
    subject: Annotated[str, Field(min_length=1, max_length=255)]


class MembershipCreate(Strict):
    principal_ref: ExternalPrincipalRef
    role_key: RoleKey


class MembershipUpdate(Strict):
    model_config = ConfigDict(
        extra="forbid", json_schema_extra={"anyOf": [{"required": ["status"]}, {"required": ["role_key"]}]}
    )
    status: Literal["REVOKED"] | SkipJsonSchema[None] = None
    role_key: RoleKey | SkipJsonSchema[None] = None
    reason: Annotated[str, Field(min_length=1, max_length=2000)]

    @model_validator(mode="after")
    def _one_change(self) -> "MembershipUpdate":
        if self.status is None and self.role_key is None:
            raise ValueError("at least one of status and role_key is required")
        return self


class WorkspaceQuotas(Strict):
    max_concurrent_runs: NonNegative | None
    max_runs_per_hour: NonNegative | None
    max_artifact_bytes_each: NonNegative | None
    max_artifact_bytes_total: NonNegative | None


class WorkspaceQuotasUpdate(Strict):
    max_concurrent_runs: NonNegative | None = None
    max_runs_per_hour: NonNegative | None = None
    max_artifact_bytes_each: NonNegative | None = None
    max_artifact_bytes_total: NonNegative | None = None


Ceilings = Annotated[dict[BudgetKind, Decimal_], Field(max_length=8)]
Retention = Annotated[dict[RetentionClass, Annotated[int, Field(ge=1, le=3650)]], Field(max_length=7)]


class WorkspaceSettings(Strict):
    quotas: WorkspaceQuotas
    run_budget_ceilings: Ceilings
    retention_days: Retention
    updated_by: UUID | None
    updated_at: datetime
    revision: Annotated[int, Field(ge=1)]


class WorkspaceSettingsUpdate(Strict):
    quotas: WorkspaceQuotasUpdate | SkipJsonSchema[None] = None
    run_budget_ceilings: Ceilings | SkipJsonSchema[None] = None
    retention_days: Retention | SkipJsonSchema[None] = None
