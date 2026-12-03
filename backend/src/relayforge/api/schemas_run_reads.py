"""DTOs of the run read routes: actions, artifacts, the Context Inspector and reconciliation requests
(API-046..048, API-055, API-100, API-101).

Every model mirrors one schema of contracts/openapi.json. Nothing here can carry prompt text, an action's
arguments, a stored value or a secret: an action view has no arguments, an artifact view has no storage
reference and a context view is metadata and counters only.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, WithJsonSchema
from pydantic.json_schema import SkipJsonSchema

from relayforge.api.schemas import Classification, Hex64, Strict
from relayforge.api.schemas_contracts import Key100, _names_by_pattern
from relayforge.api.schemas_governance import Count, EvidenceRef, ResourceVersion, Usage

ArtifactKind = Literal[
    "INPUT_FILE",
    "REVIEW_PAYLOAD",
    "CONTEXT_REF",
    "RESPONSE",
    "REPORT",
    "EXPORT",
    "PROMPT_TEMPLATE",
    "ATTACHMENT",
]
ContentType = Literal["text/csv", "text/plain", "application/json", "application/pdf", "application/x-ndjson"]
Counters20 = Annotated[
    dict[Key100, Annotated[int, Field(ge=0)]], Field(max_length=20, json_schema_extra=_names_by_pattern)
]
Counters100 = Annotated[
    dict[Key100, Annotated[int, Field(ge=0)]], Field(max_length=100, json_schema_extra=_names_by_pattern)
]
Resolution = Literal["VERIFY_NOW", "CONFIRM_SUCCESS", "CONFIRM_NO_EFFECT", "MARK_FAILED"]


# ---- actions ----------------------------------------------------------------------------------------
class ActionCapability(Strict):
    id: UUID
    key: str
    version: int


class AttemptView(Strict):
    attempt_no: int
    state: str
    started_at: datetime
    finished_at: datetime | None
    error_code: str | None
    retryable: bool | None


class ReceiptView(Strict):
    external_reference: str | None
    verification_state: Literal["PENDING", "VERIFIED_SUCCESS", "VERIFIED_NO_EFFECT", "DISCREPANCY", "UNKNOWN"]
    verified_at: datetime | None
    attested: bool


class ActionView(Strict):
    id: UUID
    run_id: UUID
    step_id: UUID
    capability: ActionCapability
    effect_class: Literal["READ", "WRITE"]
    status: str
    status_reason: str | None
    resolution_basis: Annotated[
        Literal["VERIFIED", "MANUAL_ATTESTATION"] | None,
        WithJsonSchema({"type": ["string", "null"], "enum": ["VERIFIED", "MANUAL_ATTESTATION", None]}),
    ]
    risk_class: str
    desired_outcome: str
    destination: str
    canonical_hash: Hex64
    resource_versions: list[ResourceVersion]
    attempts: list[AttemptView]
    receipt: ReceiptView | None
    revision: int
    created_at: datetime
    updated_at: datetime


class ReconcileRequest(Strict):
    resolution: Resolution
    reason: Annotated[str, Field(min_length=1, max_length=2000)]
    evidence_refs: list[EvidenceRef] | SkipJsonSchema[None] = None


class Reconciliation(Strict):
    id: UUID
    action_id: UUID
    resolution: str
    resolution_basis: str | None
    state: Literal["PERSISTED", "DELIVERED", "APPLIED", "REJECTED"]
    created_at: datetime


# ---- artifacts --------------------------------------------------------------------------------------
class Artifact(Strict):
    id: UUID
    kind: ArtifactKind
    content_type: ContentType
    byte_size: Annotated[int, Field(ge=0)]
    checksum_sha256: Hex64
    sensitivity: Classification
    retention_class: Annotated[str, Field(min_length=1, max_length=100)]
    expires_at: datetime | None
    legal_hold: bool
    state: Literal["ACTIVE", "DELETED"]
    created_by: UUID | None
    source_run_id: UUID | None
    original_name: Annotated[str, Field(max_length=255)] | None
    created_at: datetime


# ---- Context Inspector ------------------------------------------------------------------------------
class ContextSectionView(Strict):
    kind: Literal["TRUSTED_INSTRUCTIONS", "TASK_STATE", "TOOL_SCHEMAS", "EVIDENCE", "HISTORY"]
    item_count: Annotated[int, Field(ge=0)]
    estimated_tokens: Annotated[int, Field(ge=0)]


class ContextFactRef(Strict):
    entity_id: UUID
    revision_no: Annotated[int, Field(ge=1)]
    provenance_ref: Annotated[str, Field(max_length=200)] | None


class ContextNote(Strict):
    kind: Literal["COMPACTION", "RETRIEVAL", "INVALIDATION"]
    code: Annotated[str, Field(min_length=1, max_length=100)]
    detail: Annotated[str, Field(max_length=300)] | None


class ContextDependencyRef(Strict):
    dep_type: Annotated[str, Field(min_length=1, max_length=50)]
    dep_id: Annotated[str, Field(min_length=1, max_length=100)]
    revision_no: Annotated[int, Field(ge=0)]


class ContextBudgetView(Strict):
    context_limit: Annotated[int, Field(ge=0)]
    output_reserve: Annotated[int, Field(ge=0)]
    safety_margin: Annotated[int, Field(ge=0)]
    working_input_limit: Annotated[int, Field(ge=0)]
    granted: Counters20


class ContextModelCall(Strict):
    id: UUID
    model_profile_id: UUID
    outcome: Literal["PROPOSAL", "FAILED", "DISCARDED_STALE"]
    failure_code: Annotated[str, Field(max_length=100)] | None
    reserved_tokens: Annotated[int, Field(ge=0)]
    usage: Usage
    started_at: datetime
    finished_at: datetime | None


class ContextEnvelopeView(Strict):
    envelope_id: UUID
    step_id: UUID | None
    plan_revision_no: Annotated[int, Field(ge=1)]
    envelope_hash: Hex64
    dependency_vector_hash: Hex64
    composition: Annotated[list[ContextSectionView], Field(max_length=20)]
    fact_revisions: Annotated[list[ContextFactRef], Field(max_length=1000)]
    selected_capability_ids: Annotated[list[UUID], Field(max_length=200)]
    notes: Annotated[list[ContextNote], Field(max_length=100)]
    token_budget: Annotated[int, Field(ge=1)]
    estimated_input_tokens: Annotated[int, Field(ge=0)]
    input_tokens: Count
    invalidated_at: datetime | None
    invalidation_reason: Annotated[str, Field(max_length=200)] | None
    dependency_revisions: Annotated[list[ContextDependencyRef], Field(max_length=1000)]
    budget: ContextBudgetView | None
    sanitization: Counters100
    destination_class: Classification | None
    estimator: Annotated[str, Field(max_length=64)] | None
    model_calls: Annotated[list[ContextModelCall], Field(max_length=20)]
    created_at: datetime


class RunContext(Strict):
    run_id: UUID
    step_id: UUID | None
    envelopes: Annotated[list[ContextEnvelopeView], Field(max_length=100)]
