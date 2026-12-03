"""Contract DTOs (API_CONTRACTS section 4.1, DATA-T13..T15). contracts/openapi.json is canonical."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AfterValidator, Field, WithJsonSchema
from pydantic.json_schema import SkipJsonSchema

from relayforge.api.schemas import (
    BudgetKind,
    Decimal_,
    EvalKind,
    Hex64,
    JsonDocument,
    JsonValue,
    RunMode,
    Strict,
)

_UNIQUE = {"uniqueItems": True}


def _names_by_pattern(schema: dict[str, Any]) -> None:
    """Pydantic renders pattern keys as patternProperties. The contract states them as propertyNames."""
    patterns = schema.pop("patternProperties", None)
    if patterns:
        ((pattern, value),) = patterns.items()
        schema["propertyNames"] = {"pattern": pattern}
        schema["additionalProperties"] = value


def _unique(value: list[Any]) -> list[Any]:
    if len(set(map(str, value))) != len(value):
        raise ValueError("items must be unique")
    return value


UuidSet50 = Annotated[list[UUID], Field(max_length=50, json_schema_extra=_UNIQUE), AfterValidator(_unique)]
UuidSet200 = Annotated[list[UUID], Field(max_length=200, json_schema_extra=_UNIQUE), AfterValidator(_unique)]
NameSet50 = Annotated[
    list[Annotated[str, Field(min_length=1, max_length=100)]],
    Field(max_length=50, json_schema_extra=_UNIQUE),
    AfterValidator(_unique),
]
KindSet5 = Annotated[list[EvalKind], Field(max_length=5, json_schema_extra=_UNIQUE), AfterValidator(_unique)]

Key100 = Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]{1,100}$")]
Positive = Annotated[int, Field(ge=1)]


class BusinessAssertion(Strict):
    description: Annotated[str, Field(min_length=1, max_length=500)]
    capability_key: Annotated[str, Field(min_length=1, max_length=200)] | SkipJsonSchema[None] = None
    parameters: Annotated[
        dict[
            str,
            Annotated[str | int | float | bool, WithJsonSchema({"type": ["string", "number", "boolean"]})],
        ],
        Field(max_length=20),
    ]


class ApprovalPolicy(Strict):
    minimum_risk_class: Literal["LOW", "MEDIUM", "HIGH"] | SkipJsonSchema[None] = None
    expires_in_seconds: Annotated[int, Field(ge=60, le=604800)] | SkipJsonSchema[None] = None


class EvaluationRequirements(Strict):
    required_kinds: KindSet5 | SkipJsonSchema[None] = None
    min_cases: Annotated[int, Field(ge=1)] | SkipJsonSchema[None] = None
    min_pass_rate: Decimal_ | SkipJsonSchema[None] = None


class StepNode(Strict):
    step_key: Annotated[str, Field(min_length=1, max_length=100)]
    title: Annotated[str, Field(min_length=1, max_length=200)]
    capability_ids: UuidSet50
    depends_on: NameSet50


class StepGraphContext(Strict):
    field_allowlist: (
        Annotated[
            dict[
                Key100,
                Annotated[list[Annotated[str, Field(min_length=1, max_length=200)]], Field(max_length=200)],
            ],
            Field(max_length=100, json_schema_extra=_names_by_pattern),
        ]
        | SkipJsonSchema[None]
    ) = None
    constraints: (
        Annotated[list[Annotated[str, Field(min_length=1, max_length=500)]], Field(max_length=100)]
        | SkipJsonSchema[None]
    ) = None


Name255 = Annotated[str, Field(min_length=1, max_length=255)]
QueryName = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_.-]{0,99}$")]


class DeterministicCapabilities(Strict):
    file: Name255
    query: Name255
    match: Name255


class DeterministicBaselineFormat(Strict):
    category_map: Annotated[dict[str, str], Field(min_length=1, max_length=100)]
    key_field: Name255 | SkipJsonSchema[None] = None
    exceptions_field: Name255 | SkipJsonSchema[None] = None
    category_field: Name255 | SkipJsonSchema[None] = None
    difference_field: Name255 | SkipJsonSchema[None] = None
    inputs_field: Name255 | SkipJsonSchema[None] = None
    left_input: Name255 | SkipJsonSchema[None] = None
    right_input: Name255 | SkipJsonSchema[None] = None
    matched_category: Name255 | SkipJsonSchema[None] = None


class DeterministicBlock(Strict):
    capabilities: DeterministicCapabilities
    query: QueryName
    baseline_format: DeterministicBaselineFormat
    digest_fields: Annotated[
        list[Name255], Field(min_length=1, max_length=100, json_schema_extra=_UNIQUE), AfterValidator(_unique)
    ]
    key_field: Name255 | SkipJsonSchema[None] = None
    amount_field: Name255 | SkipJsonSchema[None] = None
    currency_field: Name255 | SkipJsonSchema[None] = None
    tolerance: Decimal_ | SkipJsonSchema[None] = None
    max_rows: Annotated[int, Field(ge=1, le=50000)] | SkipJsonSchema[None] = None
    explain: bool | SkipJsonSchema[None] = None
    exact_fields: (
        Annotated[list[Name255], Field(max_length=100, json_schema_extra=_UNIQUE), AfterValidator(_unique)]
        | SkipJsonSchema[None]
    ) = None


class StepGraph(Strict):
    steps: Annotated[list[StepNode], Field(max_length=100)] | SkipJsonSchema[None] = None
    context: StepGraphContext | SkipJsonSchema[None] = None
    execution_mode: Literal["planner", "deterministic"] | SkipJsonSchema[None] = None
    deterministic: DeterministicBlock | SkipJsonSchema[None] = None


Budgets = Annotated[dict[BudgetKind, Annotated[float, Field(ge=0)]], Field(max_length=8)]
Assertions = Annotated[
    dict[Key100, BusinessAssertion], Field(max_length=200, json_schema_extra=_names_by_pattern)
]


class ContractDraft(Strict):
    input_schema: JsonDocument
    output_schema: JsonDocument
    business_assertions: Assertions
    budgets: Budgets
    default_mode: RunMode
    approval_policy: ApprovalPolicy
    evaluation_requirements: EvaluationRequirements
    step_graph: StepGraph
    capability_ids: UuidSet200
    prompt_version_id: UUID
    model_profile_id: UUID
    policy_version_id: UUID
    privacy_version_id: UUID


class ContractValidationIssue(Strict):
    path: Annotated[str, Field(max_length=500)]
    code: Annotated[str, Field(max_length=100)]
    severity: Literal["ERROR", "WARNING"]
    message: Annotated[str, Field(max_length=500)]


class ContractValidation(Strict):
    valid: bool
    issues: Annotated[list[ContractValidationIssue], Field(max_length=200)]


class ContractRevision(Strict):
    id: UUID
    contract_id: UUID
    revision_no: Positive
    state: Literal["DRAFT", "PUBLISHED"]
    input_schema: JsonDocument
    output_schema: JsonDocument
    business_assertions: Assertions
    budgets: Budgets
    default_mode: RunMode
    approval_policy: ApprovalPolicy
    evaluation_requirements: EvaluationRequirements
    step_graph: StepGraph
    capability_ids: UuidSet200
    prompt_version_id: UUID
    model_profile_id: UUID
    policy_version_id: UUID
    privacy_version_id: UUID
    content_hash: Hex64
    published_at: datetime | None
    published_by: UUID | None
    validation: ContractValidation | None
    created_at: datetime
    updated_at: datetime
    revision: Positive


class ContractRevisionSummary(Strict):
    id: UUID
    contract_id: UUID
    revision_no: Positive
    state: Literal["DRAFT", "PUBLISHED"]
    content_hash: Hex64
    prompt_version_id: UUID
    model_profile_id: UUID
    policy_version_id: UUID
    privacy_version_id: UUID
    published_at: datetime | None
    created_at: datetime
    updated_at: datetime
    revision: Positive


class Contract(Strict):
    id: UUID
    name: Annotated[str, Field(min_length=1, max_length=120)]
    latest_published_revision_id: UUID | None
    draft_revision_id: UUID | None
    created_by: UUID
    created_at: datetime
    updated_at: datetime
    revision: Positive


class ContractCreate(Strict):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    draft: ContractDraft


class ContractDraftCreate(Strict):
    base_revision_id: UUID | SkipJsonSchema[None] = None


class ContractPublishRequest(Strict):
    draft_revision_id: UUID
    expected_content_hash: Hex64


class ContractDiffChange(Strict):
    path: Annotated[str, Field(min_length=1, max_length=500)]
    before: JsonValue
    after: JsonValue


class ContractDiff(Strict):
    from_revision_no: Positive
    to_revision_no: Positive
    changes: Annotated[list[ContractDiffChange], Field(max_length=1000)]
