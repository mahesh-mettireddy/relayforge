"""Grant DTOs (API_CONTRACTS section 4.1, DATA-T04)."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field
from pydantic.json_schema import SkipJsonSchema

from relayforge.api.schemas import Permission, Strict


class Grant(Strict):
    id: UUID
    principal_id: UUID
    permission: Permission
    resource_type: Annotated[str, Field(min_length=1, max_length=100)]
    resource_id: UUID | None
    status: Literal["ACTIVE", "REVOKED"]
    expires_at: datetime | None
    granted_by: UUID
    revoked_at: datetime | None
    created_at: datetime
    updated_at: datetime
    revision: Annotated[int, Field(ge=1)]


class GrantCreate(Strict):
    principal_id: UUID
    permission: Permission
    resource_type: Annotated[str, Field(min_length=1, max_length=100)]
    resource_id: UUID | SkipJsonSchema[None] = None
    expires_at: datetime | SkipJsonSchema[None] = None
