"""Request and result types used by the ports (API_CONTRACTS section 9). Framework-free dataclasses."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID

from relayforge.domain.approval import ApprovalStatus
from relayforge.domain.command import CommandState, CommandType
from relayforge.domain.ids import ActionId, CapabilityId, RunId
from relayforge.domain.proposal import Proposal
from relayforge.domain.run import Run
from relayforge.domain.values import RunMode, Usage

JsonObject = Mapping[str, Any]


class PolicyOutcome(StrEnum):
    ALLOW = "ALLOW"
    DENY = "DENY"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"


class StartResult(StrEnum):
    STARTED = "STARTED"
    ALREADY_EXISTS = "ALREADY_EXISTS"


class DeliveryResult(StrEnum):
    ACCEPTED = "ACCEPTED"
    WORKFLOW_ABSENT = "WORKFLOW_ABSENT"


class WorkflowStatus(StrEnum):
    RUNNING = "RUNNING"
    CLOSED = "CLOSED"
    ABSENT = "ABSENT"


class DispatchOutcome(StrEnum):
    SUCCESS_REPORTED = "SUCCESS_REPORTED"
    DEFINITIVE_FAILURE = "DEFINITIVE_FAILURE"
    NOT_SENT = "NOT_SENT"
    UNKNOWN = "UNKNOWN"


class ReconcileOutcome(StrEnum):
    FOUND = "FOUND"
    ABSENT = "ABSENT"
    INCONCLUSIVE = "INCONCLUSIVE"


class IdempotencyOutcome(StrEnum):
    NEW = "NEW"
    REPLAY = "REPLAY"
    CONFLICT = "CONFLICT"
    IN_PROGRESS = "IN_PROGRESS"


class VerificationOutcome(StrEnum):
    VERIFIED_SUCCESS = "VERIFIED_SUCCESS"
    VERIFIED_NO_EFFECT = "VERIFIED_NO_EFFECT"
    DISCREPANCY = "DISCREPANCY"
    UNKNOWN = "UNKNOWN"


class HealthStatus(StrEnum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class RunRef:
    tenant_id: UUID
    run_id: RunId


@dataclass(frozen=True)
class SignalRef:
    """Wake-up only: `{tenant_id, run_id, watermark}` (OBX-I-04). Never an untrusted payload."""

    kind: str
    watermark: int


@dataclass(frozen=True)
class AdmissionRequest:
    contract_revision_id: UUID
    mode: RunMode
    input: JsonObject
    submission_key: str


@dataclass(frozen=True)
class AdmissionResult:
    run: Run
    replayed: bool


@dataclass(frozen=True)
class TransitionRequest:
    event: str
    target: str | None = None
    event_key: str | None = None
    details: JsonObject = field(default_factory=dict)


@dataclass(frozen=True)
class TransitionResult:
    run: Run
    applied: bool  # False for a duplicate event_key (STM-G-03)


@dataclass(frozen=True)
class CommandRequest:
    command_id: UUID
    command_type: CommandType
    expected_control_revision: int | None
    payload: JsonObject = field(default_factory=dict)


@dataclass(frozen=True)
class CommandAcceptance:
    command_id: UUID
    command_seq: int
    state: CommandState


@dataclass(frozen=True)
class CommandOutcome:
    command_id: UUID
    state: CommandState
    reason_code: str | None = None


@dataclass(frozen=True)
class RunSnapshot:
    run: Run
    last_event_sequence: int


@dataclass(frozen=True)
class RunEventRecord:
    sequence: int
    event_type: str
    payload: JsonObject


@dataclass(frozen=True)
class EventPage:
    events: Sequence[RunEventRecord]
    next_after_sequence: int | None


@dataclass(frozen=True)
class PlanRequest:
    run_id: RunId
    plan_revision: int
    goal: str
    capability_ids: Sequence[CapabilityId]


@dataclass(frozen=True)
class PlanDecision:
    proposal: Proposal
    usage: Usage


@dataclass(frozen=True)
class ModelRequest:
    run_id: RunId
    envelope: JsonObject
    max_output_tokens: int


@dataclass(frozen=True)
class ModelFailure:
    code: str
    retryable: bool


@dataclass(frozen=True)
class ModelResult:
    """Proposal or typed failure, always with Usage (PORT-25)."""

    usage: Usage
    proposal: Proposal | None = None
    failure: ModelFailure | None = None

    def __post_init__(self) -> None:
        if (self.proposal is None) == (self.failure is None):
            raise ValueError("exactly one of proposal and failure")


@dataclass(frozen=True)
class ContextRequest:
    run_id: RunId
    task: str
    token_budget: int


@dataclass(frozen=True)
class ContextEnvelope:
    run_revision: int
    content: JsonObject
    provenance: Sequence[str]
    dependency_vector_hash: bytes


@dataclass(frozen=True)
class PolicyRequest:
    run_id: RunId
    action_id: ActionId
    capability_id: CapabilityId
    action_hash: bytes
    mode: RunMode
    data_class: str
    destination: str


@dataclass(frozen=True)
class PolicyDecision:
    outcome: PolicyOutcome
    rule_ids: Sequence[str]
    policy_version: int


@dataclass(frozen=True)
class FilterRequest:
    payload: JsonObject
    direction: str  # "INPUT" | "OUTPUT"


@dataclass(frozen=True)
class FilterResult:
    allowed: bool
    sanitized: JsonObject | None
    counters: Mapping[str, int]


@dataclass(frozen=True)
class ActionBinding:
    action_id: ActionId
    run_id: RunId
    action_hash: bytes
    dependency_vector_hash: bytes
    bound_resources: Sequence[tuple[UUID, int]]
    expires_at: datetime


@dataclass(frozen=True)
class Decision:
    approve: bool
    action_hash: bytes
    reason: str | None = None


@dataclass(frozen=True)
class ApprovalRecord:
    approval_id: UUID
    status: ApprovalStatus
    revision: int
    action_hash: bytes


@dataclass(frozen=True)
class EffectiveApproval:
    approval_id: UUID
    status: ApprovalStatus
    expires_at: datetime
    dependency_vector_current: bool


@dataclass(frozen=True)
class DiscoveryScope:
    connector_revision_id: UUID | None = None


@dataclass(frozen=True)
class FingerprintCheck:
    matches: bool
    expected: str
    actual: str


@dataclass(frozen=True)
class ReadCall:
    capability_id: CapabilityId
    capability_version: int
    arguments: JsonObject
    max_rows: int


@dataclass(frozen=True)
class ReadResult:
    data: JsonObject
    resource_version: str | None
    truncated: bool
    provenance: Sequence[str]


@dataclass(frozen=True)
class WriteCall:
    capability_id: CapabilityId
    capability_version: int
    arguments: JsonObject
    idempotency_key: str
    fencing_generation: int | None = None


@dataclass(frozen=True)
class WriteGuarantees:
    idempotent: bool
    fencing: bool
    reconcile: bool


@dataclass(frozen=True)
class ValidationOutcome:
    ok: bool
    errors: Sequence[str] = ()


@dataclass(frozen=True)
class DispatchResult:
    outcome: DispatchOutcome
    receipt: JsonObject | None = None


@dataclass(frozen=True)
class ArtifactMeta:
    media_type: str
    size_bytes: int
    sha256: bytes
    sensitivity: str
    retention: str


@dataclass(frozen=True)
class ArtifactRef:
    artifact_id: UUID
    sha256: bytes


@dataclass(frozen=True)
class ArtifactContent:
    meta: ArtifactMeta
    data: bytes


@dataclass(frozen=True)
class DeletionBasis:
    policy: str


@dataclass(frozen=True)
class GradeRequest:
    eval_run_id: UUID
    case_id: str
    output: JsonObject


@dataclass(frozen=True)
class GradeResult:
    passed: bool | None  # None is INCONCLUSIVE
    denominator: int
    detail: str


@dataclass(frozen=True)
class EvaluationReport:
    eval_run_id: UUID
    report_hash: bytes


@dataclass(frozen=True)
class ActivationRequest:
    contract_revision_id: UUID
    manifest: JsonObject
    expires_at: datetime


@dataclass(frozen=True)
class ActivationRecord:
    activation_id: UUID
    manifest_hash: bytes
    revision: int


@dataclass(frozen=True)
class EffectiveActivationRecord:
    activation_id: UUID
    status: str
    reason: str | None


@dataclass(frozen=True)
class AuditEvent:
    event_type: str
    subject_type: str
    subject_id: UUID | None
    details: JsonObject = field(default_factory=dict)


@dataclass(frozen=True)
class ConnectorValidationRequest:
    connector_revision_id: UUID


@dataclass(frozen=True)
class ValidationCheck:
    name: str
    passed: bool
    detail: str = ""


@dataclass(frozen=True)
class ValidationReport:
    outcome: str  # PASSED | FAILED | INCONCLUSIVE
    checks: Sequence[ValidationCheck]
    not_tested: Sequence[str]


@dataclass(frozen=True)
class HealthResult:
    status: HealthStatus
    observed_at: datetime


@dataclass(frozen=True)
class ReconcileLookup:
    action_id: ActionId
    idempotency_key: str
    marker: str | None = None


@dataclass(frozen=True)
class ReconcileResult:
    outcome: ReconcileOutcome
    evidence: JsonObject | None = None


@dataclass(frozen=True)
class ClaimExpectations:
    action_hash: bytes
    dependency_vector_hash: bytes
    approval_id: UUID | None
    expected_control_revision: int


class ClaimOutcome(StrEnum):
    CLAIMED = "CLAIMED"
    DENIED = "DENIED"
    ALREADY_CLAIMED = "ALREADY_CLAIMED"


@dataclass(frozen=True)
class ClaimResult:
    outcome: ClaimOutcome
    attempt_no: int | None
    fencing_generation: int | None
    reason_code: str | None = None


@dataclass(frozen=True)
class OutboxRow:
    row_id: UUID
    kind: str
    run_id: UUID | None
    claim_generation: int
    payload: JsonObject


@dataclass(frozen=True)
class IdempotencyState:
    outcome: IdempotencyOutcome
    stored_response: JsonObject | None = None


@dataclass(frozen=True)
class VerifiedValue:
    value: JsonObject
    amount: Decimal | None = None
    currency: str | None = None


@dataclass(frozen=True)
class EntityRevision:
    entity_id: UUID
    revision_no: int


@dataclass(frozen=True)
class VerifyRequest:
    action_id: ActionId
    verification_capability_id: CapabilityId
    expected_invariant: JsonObject


@dataclass(frozen=True)
class VerificationResult:
    outcome: VerificationOutcome
    observed: JsonObject | None = None


@dataclass(frozen=True)
class SecretRef:
    name: str
    version: str | None = None


@dataclass(frozen=True)
class SecretValue:
    """Holder that never reveals the value in repr or logs."""

    _value: bytes = field(repr=False)

    def reveal(self) -> bytes:
        return self._value

    def __repr__(self) -> str:
        return "SecretValue(***)"


@dataclass(frozen=True)
class RunAggregate:
    run: Run
    goal_revision: int
    plan_revision: int
