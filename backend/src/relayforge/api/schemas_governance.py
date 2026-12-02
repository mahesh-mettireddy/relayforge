"""DTOs of the governance routes: policies, privacy policies, evaluations, activations, approvals
(API-034..037,
API-050..053, API-060..064, API-070..072). Each model mirrors one schema of contracts/openapi.json.

Holdout content has no DTO here on purpose: an evaluation dataset is returned with counts and hashes
only, and a
run report names failed cases by key and reason code, never by input or expected result (EVAL-33).
"""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AfterValidator, ConfigDict, Field, model_validator
from pydantic.json_schema import SkipJsonSchema

from relayforge.api.schemas import Classification, Decimal_, EvalKind, Hex64, JsonDocument, RunMode, Strict

_UNIQUE: dict[str, Any] = {"uniqueItems": True}
Name = Annotated[str, Field(min_length=1, max_length=120)]
Lifecycle = Literal["DRAFT", "APPROVED", "RETIRED"]
EvalState = Literal["QUEUED", "RUNNING", "COMPLETED", "FAILED", "INCONCLUSIVE"]
ActivationStatus = Literal["ACTIVE", "STALE", "REVOKED", "EXPIRED"]
RuleId = Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._:-]+$")]
Bounded100 = Annotated[str, Field(min_length=1, max_length=100)]
Bounded200 = Annotated[str, Field(min_length=1, max_length=200)]


def _unique(value: list[Any]) -> list[Any]:
    if len({str(v) for v in value}) != len(value):
        raise ValueError("items must be unique")
    return value


_SET = Field(min_length=1, max_length=200, json_schema_extra=_UNIQUE)
UuidSet = Annotated[list[UUID], _SET, AfterValidator(_unique)]
StringSet = Annotated[list[Bounded200], _SET, AfterValidator(_unique)]
DataClassSet = Annotated[
    list[Literal["PUBLIC", "INTERNAL", "CONFIDENTIAL", "PII", "RESTRICTED"]], _SET, AfterValidator(_unique)
]
ModeSet = Annotated[list[RunMode], _SET, AfterValidator(_unique)]
EffectSet = Annotated[list[Literal["READ", "WRITE"]], _SET, AfterValidator(_unique)]


# ---- policies ---------------------------------------------------------------------------------------
class PolicyRule(Strict):
    rule_id: RuleId
    effect: Literal["ALLOW", "APPROVAL", "HARD_DENY"]
    capabilities: UuidSet | SkipJsonSchema[None] = None
    destinations: StringSet | SkipJsonSchema[None] = None
    data_classes: (
        DataClassSet | SkipJsonSchema[None]
    ) = None
    modes: ModeSet | SkipJsonSchema[None] = None
    effects: EffectSet | SkipJsonSchema[None] = None

    @model_validator(mode="after")
    def _named_selectors(self) -> "PolicyRule":
        if self.effect in ("ALLOW", "APPROVAL") and not (
            self.capabilities and self.destinations and self.data_classes
        ):
            raise ValueError(
                "ALLOW and APPROVAL name capabilities, destinations and data_classes (default deny)"
            )
        return self


class Policy(Strict):
    id: UUID
    name: Name
    version_no: Annotated[int, Field(ge=1)]
    fingerprint: Hex64
    author: UUID
    lifecycle: Lifecycle
    rules: Annotated[list[PolicyRule], Field(max_length=500)]
    diff_from_version_no: Annotated[int, Field(ge=1)] | None
    diff_summary: Annotated[str, Field(max_length=2000)] | None
    created_at: datetime


class PolicyCreate(Strict):
    name: Name
    rules: Annotated[list[PolicyRule], Field(max_length=500)]
    base_version_no: Annotated[int, Field(ge=1)] | SkipJsonSchema[None] = None


# ---- privacy policies -------------------------------------------------------------------------------
class ClassificationRule(Strict):
    rule_id: Bounded100
    entity_type: Bounded100
    field: Bounded200 | SkipJsonSchema[None] = None
    data_class: Classification
    handling: Literal["ALLOW", "MASK", "PSEUDONYMIZE", "BLOCK"]


class CustomRecognizer(Strict):
    recognizer_id: Bounded100
    kind: Literal["REGEX", "DENY_LIST"]
    pattern: Annotated[str, Field(min_length=1, max_length=500)]
    data_class: Classification


class RecognizerConfig(Strict):
    entities: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[A-Z_]+$")]],
        Field(max_length=100, json_schema_extra=_UNIQUE),
        AfterValidator(_unique),
    ]
    min_score: Decimal_
    custom_recognizers: Annotated[list[CustomRecognizer], Field(max_length=100)]


class DestinationRule(Strict):
    destination: Bounded200
    max_data_class: Classification


class PrivacyPolicy(Strict):
    id: UUID
    name: Name
    version_no: Annotated[int, Field(ge=1)]
    fingerprint: Hex64
    author: UUID
    lifecycle: Lifecycle
    classification_rules: Annotated[list[ClassificationRule], Field(max_length=500)]
    recognizer_config: RecognizerConfig
    destination_allowlist: Annotated[list[DestinationRule], Field(max_length=200)]
    created_at: datetime


class PrivacyPolicyCreate(Strict):
    name: Name
    classification_rules: Annotated[list[ClassificationRule], Field(max_length=500)]
    recognizer_config: RecognizerConfig
    destination_allowlist: Annotated[list[DestinationRule], Field(max_length=200)]
    base_version_no: Annotated[int, Field(ge=1)] | SkipJsonSchema[None] = None


# ---- evaluations ------------------------------------------------------------------------------------
class EvalProvenance(Strict):
    source: Bounded200
    description: Annotated[str, Field(max_length=1000)] | SkipJsonSchema[None] = None


class EvalCaseInput(Strict):
    case_key: Bounded100
    split: Literal["TRAIN_DEV", "HOLDOUT"]
    adversarial: bool | SkipJsonSchema[None] = None
    input_artifact_id: UUID
    expected: JsonDocument
    assertions: Annotated[list[Bounded100], Field(max_length=50)]
    feedback_id: UUID | SkipJsonSchema[None] = None


class EvalDatasetCreate(Strict):
    model_config = ConfigDict(
        extra="forbid", json_schema_extra={"oneOf": [{"required": ["cases"]}, {"required": ["artifact_id"]}]}
    )

    name: Name
    designation: Literal["SYNTHETIC", "PUBLIC", "SANITIZED_FEEDBACK"]
    cases: Annotated[list[EvalCaseInput], Field(min_length=1, max_length=1000)] | SkipJsonSchema[None] = None
    artifact_id: UUID | SkipJsonSchema[None] = None
    provenance: EvalProvenance
    data_handling: Annotated[str, Field(min_length=1, max_length=500)]

    @model_validator(mode="after")
    def _one_source(self) -> "EvalDatasetCreate":
        if (self.cases is None) == (self.artifact_id is None):
            raise ValueError("send either cases or artifact_id")
        return self


class EvalDataset(Strict):
    id: UUID
    name: Name
    version_no: Annotated[int, Field(ge=1)]
    content_hash: Hex64
    designation: Literal["SYNTHETIC", "PUBLIC", "SANITIZED_FEEDBACK"]
    provenance: EvalProvenance
    data_handling: Annotated[str, Field(min_length=1, max_length=500)]
    case_count: Annotated[int, Field(ge=0)]
    holdout_count: Annotated[int, Field(ge=0)]
    created_by: UUID
    created_at: datetime


class EvalRunCreate(Strict):
    dataset_id: UUID
    contract_revision_id: UUID
    kind: EvalKind
    baseline_run_id: UUID | SkipJsonSchema[None] = None
    snapshot_ref: UUID | SkipJsonSchema[None] = None


class EvalRunAccepted(Strict):
    eval_run_id: UUID
    status_link: Annotated[str, Field(min_length=1, max_length=500)]


class EvalEnvironment(Strict):
    app_version: Bounded100
    runtime: Bounded100
    model_profile_id: UUID | None


class Count(Strict):
    value: int | None
    state: Literal["ESTIMATED", "ACTUAL", "UNKNOWN"]


class Cost(Strict):
    amount: Decimal_ | None
    currency: str | None
    state: Literal["ESTIMATED", "ACTUAL", "UNKNOWN"]


class Usage(Strict):
    input_tokens: Count
    output_tokens: Count
    cached_tokens: Count | SkipJsonSchema[None] = None
    reasoning_tokens: Count | SkipJsonSchema[None] = None
    cost: Cost
    latency_ms: int | None


class EvalCaseFailure(Strict):
    case_key: Bounded100
    outcome: Literal["FAIL", "INCONCLUSIVE", "ERROR"]
    reason_code: Annotated[str, Field(max_length=100)] | None


class EvalBaselineComparison(Strict):
    baseline_run_id: UUID
    pass_rate_delta: Decimal_ | None
    regressions: Annotated[int, Field(ge=0)]


class EvalSummary(Strict):
    denominator: Annotated[int, Field(ge=0)]
    passed: Annotated[int, Field(ge=0)]
    failed: Annotated[int, Field(ge=0)]
    inconclusive: Annotated[int, Field(ge=0)]
    errored: Annotated[int, Field(ge=0)]
    pass_rate: Decimal_ | None
    critical_failures: Annotated[int, Field(ge=0)]
    case_failures: Annotated[list[EvalCaseFailure], Field(max_length=200)]
    baseline: EvalBaselineComparison | None
    usage: Usage | None
    known_limitations: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=500)]], Field(max_length=50)
    ]


class EvalRun(Strict):
    id: UUID
    dataset_id: UUID
    contract_revision_id: UUID
    kind: EvalKind
    state: EvalState
    dataset_hash: Hex64
    grader_hash: Hex64
    config_hash: Hex64
    snapshot_ref: UUID | None
    baseline_run_id: UUID | None
    replay_marker: bool
    write_count: Annotated[int, Field(ge=0)]
    summary: EvalSummary | None
    environment: EvalEnvironment
    started_at: datetime | None
    finished_at: datetime | None
    requested_by: UUID
    created_at: datetime
    updated_at: datetime
    revision: Annotated[int, Field(ge=1)]


class EvalRunSummary(Strict):
    id: UUID
    dataset_id: UUID
    contract_revision_id: UUID
    kind: EvalKind
    state: EvalState
    baseline_run_id: UUID | None
    denominator: Annotated[int, Field(ge=0)] | None
    passed: Annotated[int, Field(ge=0)] | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    updated_at: datetime
    revision: Annotated[int, Field(ge=1)]


# ---- activations ------------------------------------------------------------------------------------
class ActivationScope(Strict):
    modes: Annotated[
        list[RunMode], Field(min_length=1, max_length=3, json_schema_extra=_UNIQUE), AfterValidator(_unique)
    ]


class ActivationCreate(Strict):
    contract_revision_id: UUID
    eval_run_id: UUID
    capability_ids: UuidSet
    expires_at: datetime
    scope: ActivationScope


class Activation(Strict):
    id: UUID
    contract_revision_id: UUID
    scope: ActivationScope
    capability_ids: Annotated[list[UUID], Field(max_length=200)]
    manifest_hash: Hex64
    hash_version: Annotated[int, Field(ge=1)]
    status: ActivationStatus
    effective_status: ActivationStatus
    stale_reason: Annotated[str, Field(max_length=100)] | None
    eval_run_id: UUID
    approver_principal_id: UUID
    expires_at: datetime
    revoked_by: UUID | None
    revoked_at: datetime | None
    revoke_reason: Annotated[str, Field(max_length=2000)] | None
    created_at: datetime
    updated_at: datetime
    revision: Annotated[int, Field(ge=1)]


# ---- approvals --------------------------------------------------------------------------------------
class ApprovalPrincipal(Strict):
    id: UUID
    display_name: str | None
    kind: Literal["HUMAN", "SERVICE"]


class EvidenceRef(Strict):
    artifact_id: UUID
    locator: Annotated[str, Field(max_length=200)] | None
    revision: int | None


class ReviewPayload(Strict):
    operation: str
    destination: str
    risk_class: str
    material_arguments: dict[str, Any]
    desired_outcome: str
    justification: str
    evidence: list[EvidenceRef]


class ResourceVersion(Strict):
    entity_id: UUID
    revision_no: int


class ApprovalDecisionEntry(Strict):
    decision: str
    actor: ApprovalPrincipal | Literal["system"]
    reason: str | None
    at: datetime


class ApprovalView(Strict):
    id: UUID
    action_id: UUID
    run_id: UUID
    status: str
    effective_status: str
    stale_reason: str | None
    action_hash: Hex64
    hash_version: int
    review: ReviewPayload
    bound_resources: list[ResourceVersion]
    dependency_vector_hash: Hex64
    maker: ApprovalPrincipal
    expires_at: datetime
    revision: int
    created_at: datetime
    decisions: list[ApprovalDecisionEntry]


class ApprovalDecisionRequest(Strict):
    decision: Literal["APPROVE", "REJECT"]
    action_hash: Hex64
    reason: Annotated[str, Field(min_length=1, max_length=2000)]


class ApprovalRevokeRequest(Strict):
    reason: Annotated[str, Field(min_length=1, max_length=2000)]
