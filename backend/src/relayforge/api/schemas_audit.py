"""DTOs of the audit routes (API-090..092, DATA-T50, DATA-T53).

An audit event view holds counts, rule IDs, hashes and references only (`data` is bounded and never carries a
sensitive string). The chain columns of the table are internal and never appear.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema

from relayforge.api.schemas import JsonDocument, Link, Strict


class AuditEvent(Strict):
    id: UUID
    occurred_at: datetime
    run_id: UUID | None
    action_id: UUID | None
    event_type: Annotated[str, Field(min_length=1, max_length=100)]
    actor_kind: Literal["HUMAN", "SERVICE", "SYSTEM"]
    actor_principal_id: UUID | None
    decision: Literal["ALLOW", "DENY", "APPROVAL_REQUIRED", "N_A"] | None
    rule_ids: (
        Annotated[list[Annotated[str, Field(min_length=1, max_length=100)]], Field(max_length=100)] | None
    )
    reason_code: Annotated[str, Field(max_length=100)] | None
    request_id: Annotated[str, Field(max_length=64)] | None
    trace_id: Annotated[str, Field(min_length=32, max_length=32, pattern=r"^[0-9a-f]{32}$")] | None
    data: JsonDocument
    data_ref: UUID | None


class AuditExportFilter(Strict):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    from_: Annotated[datetime, Field(alias="from")]
    to: datetime
    run_id: UUID | SkipJsonSchema[None] = None
    action_id: UUID | SkipJsonSchema[None] = None
    event_type: Annotated[str, Field(min_length=1, max_length=100)] | SkipJsonSchema[None] = None


class AuditExportCreate(Strict):
    filter: AuditExportFilter
    format: Literal["ndjson", "csv"]


class AuditExportLinks(Strict):
    self: Link
    artifact: Link | SkipJsonSchema[None] = None


class AuditExport(Strict):
    id: UUID
    requested_by: UUID
    filter: AuditExportFilter
    format: Literal["ndjson", "csv"]
    state: Literal["REQUESTED", "RUNNING", "READY", "FAILED", "EXPIRED"]
    artifact_id: UUID | None
    row_count: Annotated[int, Field(ge=0)] | None
    expires_at: datetime
    error_code: Annotated[str, Field(max_length=100)] | None
    links: AuditExportLinks
    created_at: datetime
    updated_at: datetime
    revision: Annotated[int, Field(ge=1)]
