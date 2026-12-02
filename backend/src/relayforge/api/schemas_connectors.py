"""Connector, capability and validation DTOs (API_CONTRACTS section 4.1, DATA-T08..T12)."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, Field
from pydantic.json_schema import SkipJsonSchema

from relayforge.api.schemas import (
    Classification,
    ConnectorConfig,
    HealthState,
    Hex64,
    JsonDocument,
    LifecycleState,
    Protocol,
    SecretRef,
    Strict,
)

CircuitState = Literal["CLOSED", "OPEN", "HALF_OPEN"]
Name = Annotated[str, Field(min_length=1, max_length=120)]


def _unique(values: list[str]) -> list[str]:
    if len(set(values)) != len(values):
        raise ValueError("items must be unique")
    return values


Scopes = Annotated[
    list[
        Annotated[str, Field(min_length=1, max_length=259, pattern=r"^[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?$")]
    ],
    Field(max_length=50, json_schema_extra={"uniqueItems": True}),
    AfterValidator(_unique),
]


class ConnectorHealth(Strict):
    health_state: HealthState
    circuit_state: CircuitState
    last_probe_at: datetime | None
    detail_code: Annotated[str, Field(max_length=100)] | None


class ConnectorRevision(Strict):
    id: UUID
    connector_id: UUID
    revision_no: Annotated[int, Field(ge=1)]
    lifecycle_state: LifecycleState
    config: ConnectorConfig
    config_hash: Hex64
    manifest_hash: Hex64
    adapter_fingerprint: Annotated[str, Field(min_length=1, max_length=200)]
    read_secret_ref: SecretRef
    write_secret_ref: SecretRef | None
    network_scopes: Scopes
    trust_state: Literal["VERIFIED", "UNVERIFIED"]
    validated_at: datetime | None
    created_by: UUID
    created_at: datetime
    updated_at: datetime
    revoked_at: datetime | None
    revoke_reason: Annotated[str, Field(max_length=2000)] | None


class Capability(Strict):
    id: UUID
    connector_id: UUID
    connector_revision_id: UUID
    capability_key: Annotated[str, Field(min_length=1, max_length=200)]
    capability_version: Annotated[int, Field(ge=1)]
    descriptor_hash: Hex64
    effect_class: Literal["READ", "WRITE"]
    risk_class: Literal["LOW", "MEDIUM", "HIGH"]
    idempotency_support: Literal["NONE", "KEY", "NATURAL"]
    reconcile_support: Literal["NONE", "LOOKUP_BY_IDEMPOTENCY_KEY", "LOOKUP_BY_MARKER"]
    external_fencing: Literal["NONE", "VERSION_PRECONDITION", "CONDITIONAL_UPDATE"]
    absence_is_authoritative: bool
    credential_class: Literal["READ", "WRITE"]
    verification_capability_id: UUID | None
    verification_guarantee: Literal["INDEPENDENT_CREDENTIAL", "SAME_CREDENTIAL"]
    freshness: Literal["SOURCE_CHECK", "NONE"]
    input_schema: JsonDocument
    output_schema: JsonDocument
    data_classification: Classification
    validation_state: LifecycleState
    health_state: HealthState
    created_at: datetime


class ValidationCheck(Strict):
    check_id: Annotated[str, Field(min_length=1, max_length=100)]
    outcome: Literal["PASS", "FAIL", "INCONCLUSIVE"]
    critical: bool
    detail_code: Annotated[str, Field(max_length=100)] | None


class ValidationReport(Strict):
    id: UUID
    subject_type: Literal["CONNECTOR_REVISION", "CONTRACT_REVISION"]
    subject_id: UUID
    outcome: Literal["PENDING", "PASSED", "FAILED", "INCONCLUSIVE"]
    checks: Annotated[list[ValidationCheck], Field(max_length=200)]
    not_tested: Annotated[list[Annotated[str, Field(min_length=1, max_length=200)]], Field(max_length=200)]
    config_hash: Hex64
    started_at: datetime
    finished_at: datetime | None
    artifact_id: UUID | None
    requested_by: UUID


class Connector(Strict):
    id: UUID
    name: Name
    protocol: Protocol
    current_revision_id: UUID | None
    effective_state: Literal[
        "DISCONNECTED",
        "REGISTERED",
        "VALIDATING",
        "VALIDATED",
        "FAILED",
        "SHADOW_READY",
        "REVOKED",
        "STALE",
        "ACTIVE",
    ]
    latest_revision: ConnectorRevision | None
    health: ConnectorHealth | None
    created_by: UUID
    created_at: datetime
    updated_at: datetime
    revision: Annotated[int, Field(ge=1)]


class ConnectorDetail(Connector):
    revisions: Annotated[list[ConnectorRevision], Field(max_length=200)]
    capabilities: Annotated[list[Capability], Field(max_length=500)]
    latest_validation: ValidationReport | None


class ConnectorCreate(Strict):
    name: Name
    protocol: Protocol
    config: ConnectorConfig
    read_secret_ref: SecretRef
    write_secret_ref: SecretRef | SkipJsonSchema[None] = None
    network_scopes: Scopes


class ConnectorRevisionCreate(Strict):
    config: ConnectorConfig
    read_secret_ref: SecretRef
    write_secret_ref: SecretRef | SkipJsonSchema[None] = None
    network_scopes: Scopes
    base_revision_no: Annotated[int, Field(ge=1)]


class ConnectorValidateRequest(Strict):
    revision_id: UUID


class ValidationAccepted(Strict):
    validation_id: UUID
    status_link: Annotated[str, Field(min_length=1, max_length=500)]
