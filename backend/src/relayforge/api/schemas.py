"""Typed DTOs shared by the routes (API_CONTRACTS section 4, contracts/openapi.json is canonical).

Every model forbids extra fields and mirrors one schema of the committed contract. tests/contract compares the
schemas FastAPI generates from these models with the contract, request and response, for every served route.
Responses are validated against these models before they leave the process (`response_model`).
"""

import json
from datetime import datetime
from typing import Annotated, Any, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    WithJsonSchema,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema
from pydantic_core.core_schema import ValidationInfo

FORBIDDEN_DOCUMENT_KEYS = frozenset({"value", "secret", "password", "token", "api_key"})
MAX_DOCUMENT_BYTES = 65_536
MAX_DOCUMENT_DEPTH = 12
BUDGET_KINDS = (
    "TOKENS",
    "COST",
    "WALL_TIME_MS",
    "STEPS",
    "MODEL_CALLS",
    "TOOL_CALLS",
    "RETRIES",
    "OUTPUT_BYTES",
)
BudgetKind = Literal[
    "TOKENS", "COST", "WALL_TIME_MS", "STEPS", "MODEL_CALLS", "TOOL_CALLS", "RETRIES", "OUTPUT_BYTES"
]
RunMode = Literal["live", "shadow", "dry_run"]
HealthState = Literal["healthy", "degraded", "unavailable", "unknown"]
Classification = Literal["PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED"]
LifecycleState = Literal[
    "DISCONNECTED", "REGISTERED", "VALIDATING", "VALIDATED", "FAILED", "SHADOW_READY", "REVOKED", "STALE"
]
Protocol = Literal["SQL", "FILE", "REST", "MCP", "BUILTIN"]
EvalKind = Literal["OFFLINE", "SHADOW", "REGRESSION", "ADVERSARIAL", "REPLAY"]

Hex64 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Decimal_ = Annotated[str, Field(pattern=r"^-?[0-9]+(\.[0-9]+)?$")]
Permission = Annotated[str, Field(min_length=3, max_length=100, pattern=r"^[a-z_]+:[a-z_]+$")]
Scope = Annotated[str, Field(min_length=1, max_length=259, pattern=r"^[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _depth_ok(value: Any, depth: int = 0) -> None:
    if depth > MAX_DOCUMENT_DEPTH:
        raise ValueError("the document is nested too deeply")
    if isinstance(value, dict):
        for item in value.values():
            _depth_ok(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _depth_ok(item, depth + 1)


def _secret_key_free(value: Any) -> None:
    """Connector configuration is safe configuration: no key of any depth may be named like a secret value."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in FORBIDDEN_DOCUMENT_KEYS:
                raise ValueError("the document holds a forbidden key")
            _secret_key_free(item)
    elif isinstance(value, list):
        for item in value:
            _secret_key_free(item)


def _document(value: dict[str, Any]) -> dict[str, Any]:
    """At most 64 KiB, bounded depth, no forbidden top-level key (API_CONTRACTS section 4.1)."""
    if len(json.dumps(value, separators=(",", ":"))) > MAX_DOCUMENT_BYTES:
        raise ValueError("the document is larger than 64 KiB")
    if FORBIDDEN_DOCUMENT_KEYS & value.keys():
        raise ValueError("the document holds a forbidden key")
    _depth_ok(value)
    return value


def _safe_config(value: dict[str, Any]) -> dict[str, Any]:
    _secret_key_free(value)
    return value


JsonDocument = Annotated[
    dict[str, Any],
    AfterValidator(_document),
    WithJsonSchema(
        {
            "type": "object",
            "maxProperties": 200,
            "not": {
                "anyOf": [{"required": [k]} for k in ("value", "secret", "password", "token", "api_key")]
            },
        }
    ),
]
ConnectorConfig = Annotated[
    dict[str, Any],
    AfterValidator(_document),
    AfterValidator(_safe_config),
    WithJsonSchema(
        {
            "type": "object",
            "maxProperties": 200,
            "not": {"anyOf": [{"required": [k]} for k in sorted(FORBIDDEN_DOCUMENT_KEYS)]},
        }
    ),
]
JsonValue = Annotated[
    Any, WithJsonSchema({"type": ["string", "number", "boolean", "object", "array", "null"]})
]


# ---- identity ---------------------------------------------------------------------------------------
class PrincipalRef(Strict):
    id: UUID
    display_name: str | None
    kind: Literal["HUMAN", "SERVICE"]


class Me(Strict):
    release_profile: Literal["standard", "l1-shadow"] = "standard"
    principal: PrincipalRef
    workspace_id: UUID
    roles: Annotated[list[Annotated[str, Field(min_length=1, max_length=100)]], Field(max_length=50)]
    permissions: Annotated[list[Permission], Field(max_length=500)]


class Workspace(Strict):
    id: UUID
    slug: Annotated[str, Field(min_length=3, max_length=63, pattern=r"^[a-z0-9-]{3,63}$")]
    display_name: Annotated[str, Field(max_length=200)]


class SwitchWorkspaceRequest(Strict):
    workspace_id: UUID


T = TypeVar("T")


class Page(Strict, Generic[T]):
    items: list[T]
    next_cursor: str | None


class ReasonRequest(Strict):
    reason: Annotated[str, Field(min_length=1, max_length=2000)]


class Link(Strict):
    href: str


class SecretRef(Strict):
    """A secret by name. No field can carry a value (API-C-16)."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "if": {"properties": {"provider": {"not": {"const": "none"}}}, "required": ["provider"]},
            "then": {"required": ["ref"]},
        },
    )
    provider: Annotated[str, Field(min_length=1, max_length=64)]
    ref: Annotated[str, Field(min_length=1, max_length=200)] | SkipJsonSchema[None] = None
    version: Annotated[str, Field(max_length=100)] | None = None

    @model_validator(mode="after")
    def ref_unless_none(self) -> "SecretRef":
        if self.provider != "none" and self.ref is None:
            raise ValueError("ref is required unless provider is none")
        return self


class HealthLive(Strict):
    status: Literal["ok"]


class HealthReady(Strict):
    status: Literal["ready"]


# ---- runs (served by api/runs.py) -------------------------------------------------------------------
RunStatus = Literal[
    "CREATED",
    "QUEUED",
    "PLANNING",
    "VALIDATING",
    "AWAITING_APPROVAL",
    "EXECUTING",
    "VERIFYING",
    "RETRY_WAIT",
    "PAUSING",
    "PAUSED",
    "CANCEL_REQUESTED",
    "NEEDS_RECONCILIATION",
    "COMPLETED",
    "FAILED",
    "DENIED",
    "CANCELLED",
    "EXPIRED",
]
CommandTypeName = Literal[
    "PAUSE", "RESUME", "CANCEL", "CLARIFY", "REVISE_GOAL", "REPLAN", "REVOKE_CAPABILITY", "ADJUST_BUDGET"
]


class RunBudget(Strict):
    kind: BudgetKind
    limit: Decimal_
    reserved: Decimal_
    consumed: Decimal_
    unknown_usage_charged: Decimal_
    currency: str | None


class RunLinks(Strict):
    self: Link
    events: Link
    actions: Link
    context: Link
    artifacts: Link
    commands: Link


class Run(Strict):
    id: UUID
    contract_revision_id: UUID
    mode: RunMode
    status: RunStatus
    status_reason: str | None
    pause_requested: bool
    pause_reason: str | None
    goal: str
    goal_revision: int
    current_plan_revision: int | None
    active_step_id: UUID | None
    pending_command_count: int
    unresolved_effect_count: int
    applied_command_seq: int
    last_event_sequence: int
    revision: int
    budgets: list[RunBudget]
    created_at: datetime
    updated_at: datetime
    terminal_at: datetime | None
    projected_at: datetime
    links: RunLinks


class RunAccepted(Strict):
    run_id: UUID
    status: Literal["QUEUED"]
    status_link: Annotated[str, Field(min_length=1, max_length=500)]
    events_link: Annotated[str, Field(min_length=1, max_length=500)]
    revision: Annotated[int, Field(ge=1)]


class CommandLinks(Strict):
    run: Link


class Command(Strict):
    command_id: UUID
    command_seq: int
    type: CommandTypeName
    state: Literal["PERSISTED", "DELIVERED", "APPLIED", "REJECTED"]
    reject_reason_code: str | None
    created_at: datetime
    delivered_at: datetime | None
    resolved_at: datetime | None
    delivery: Literal["PENDING", "DELIVERED"]
    links: CommandLinks


class _Payload(Strict):
    pass


class PausePayload(_Payload):
    reason: Annotated[str, Field(max_length=500)] | SkipJsonSchema[None] = None


class ResumePayload(_Payload):
    pass


class CancelPayload(_Payload):
    reason: Annotated[str, Field(max_length=500)] | SkipJsonSchema[None] = None


class ReplanPayload(_Payload):
    reason: Annotated[str, Field(max_length=500)] | SkipJsonSchema[None] = None


class ClarifyPayload(_Payload):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"oneOf": [{"required": ["answer"]}, {"required": ["answer_artifact_id"]}]},
    )
    clarification_id: UUID
    answer: Annotated[str, Field(min_length=1, max_length=4000)] | SkipJsonSchema[None] = None
    answer_artifact_id: UUID | SkipJsonSchema[None] = None

    @model_validator(mode="after")
    def one_answer(self) -> "ClarifyPayload":
        if (self.answer is None) == (self.answer_artifact_id is None):
            raise ValueError("exactly one of answer and answer_artifact_id")
        return self


class ReviseGoalPayload(_Payload):
    expected_goal_revision: int
    goal: Annotated[str, Field(min_length=1, max_length=4000)]


class RevokeCapabilityPayload(_Payload):
    capability_id: UUID
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class AdjustBudgetPayload(_Payload):
    kind: BudgetKind
    new_limit: Decimal_
    currency: str | SkipJsonSchema[None] = None


PAYLOAD_FOR_TYPE: dict[str, type[_Payload]] = {
    "PAUSE": PausePayload,
    "RESUME": ResumePayload,
    "CANCEL": CancelPayload,
    "CLARIFY": ClarifyPayload,
    "REVISE_GOAL": ReviseGoalPayload,
    "REPLAN": ReplanPayload,
    "REVOKE_CAPABILITY": RevokeCapabilityPayload,
    "ADJUST_BUDGET": AdjustBudgetPayload,
}
CommandPayload = (
    PausePayload
    | ResumePayload
    | CancelPayload
    | ClarifyPayload
    | ReviseGoalPayload
    | ReplanPayload
    | RevokeCapabilityPayload
    | AdjustBudgetPayload
)


class CommandCreate(Strict):
    """`payload` is one of the contract's payload shapes. The shape is selected by `type` (ADR-24)."""

    type: CommandTypeName
    expected_control_revision: int | SkipJsonSchema[None] = None
    payload: CommandPayload

    @field_validator("payload", mode="before")
    @classmethod
    def select_payload(cls, value: Any, info: ValidationInfo) -> Any:
        kind = info.data.get("type")
        model = PAYLOAD_FOR_TYPE.get(kind) if isinstance(kind, str) else None
        if model is None or not isinstance(value, dict):
            return value
        return model.model_validate(value)


class CancelRequest(Strict):
    expected_control_revision: int | SkipJsonSchema[None] = None
    reason: Annotated[str, Field(max_length=500)] | SkipJsonSchema[None] = None


class RunCreate(Strict):
    contract_revision: UUID
    mode: RunMode
    goal: Annotated[str, Field(min_length=1, max_length=4000)]
    inputs: dict[str, Any]
    budgets: dict[str, float] | SkipJsonSchema[None] = None
