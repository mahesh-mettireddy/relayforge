"""Run routes: admission, reads, commands and the event stream (API-040..API-045, API-049).

Every route authenticates first (cookie with CSRF for mutations, or bearer), then checks the named permission
against the caller's grants (default deny), then works inside the tenant resolved from the identity. A run of
another tenant is not visible under row level security and reads as 404 (INV-18).
"""

import asyncio
import base64
import binascii
import json
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from relayforge.api.auth.router import Authenticator
from relayforge.api.problem import ApiError, request_id_header
from relayforge.api.stream import EventHub, StreamSession, event_stream
from relayforge.domain.command import CommandType
from relayforge.infrastructure.db.run_store import (
    TERMINAL_STATUSES,
    Caller,
    Outcome,
    RunFilter,
    RunStore,
)
from relayforge.infrastructure.db.run_stream import StreamReader
from relayforge.infrastructure.identity.sessions import AuthenticatedIdentity

KEY_PATTERN = r"^[\x20-\x7E]{8,200}$"
ALL_STATUSES = frozenset(
    {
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
        *TERMINAL_STATUSES,
    }
)
COMMAND_STATES = frozenset({"PERSISTED", "DELIVERED", "APPLIED", "REJECTED"})
Budget = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Decimal_ = Annotated[str, Field(pattern=r"^-?[0-9]+(\.[0-9]+)?$")]


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contract_revision: UUID
    mode: Literal["live", "shadow", "dry_run"]
    goal: Annotated[str, Field(min_length=1, max_length=4000)]
    inputs: dict[str, Any]
    budgets: dict[str, Budget] | None = None


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PausePayload(_Payload):
    reason: Annotated[str, Field(max_length=500)] | None = None


class ResumePayload(_Payload):
    pass


class CancelPayload(PausePayload):
    pass


class ReplanPayload(PausePayload):
    pass


class ClarifyPayload(_Payload):
    clarification_id: UUID
    answer: Annotated[str, Field(min_length=1, max_length=4000)] | None = None
    answer_artifact_id: UUID | None = None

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
    kind: Literal[
        "TOKENS", "COST", "WALL_TIME_MS", "STEPS", "MODEL_CALLS", "TOOL_CALLS", "RETRIES", "OUTPUT_BYTES"
    ]
    new_limit: Decimal_
    currency: str | None = None


PAYLOADS: dict[CommandType, type[_Payload]] = {
    CommandType.PAUSE: PausePayload,
    CommandType.RESUME: ResumePayload,
    CommandType.CANCEL: CancelPayload,
    CommandType.CLARIFY: ClarifyPayload,
    CommandType.REVISE_GOAL: ReviseGoalPayload,
    CommandType.REPLAN: ReplanPayload,
    CommandType.REVOKE_CAPABILITY: RevokeCapabilityPayload,
    CommandType.ADJUST_BUDGET: AdjustBudgetPayload,
}


class CommandCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: CommandType
    expected_control_revision: int | None = None
    payload: dict[str, Any]


class CancelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_control_revision: int | None = None
    reason: Annotated[str, Field(max_length=500)] | None = None


def _validated_payload(command: CommandType, raw: dict[str, Any]) -> dict[str, Any]:
    try:
        return PAYLOADS[command].model_validate(raw).model_dump(mode="json", exclude_none=True)
    except ValidationError as exc:
        fields = [
            {
                "field": ".".join(["payload", *map(str, e["loc"])])[:200],
                "code": str(e["type"]).upper().replace(".", "_")[:60],
                "message": "The value is not valid.",
            }
            for e in exc.errors()[:20]
        ]
        raise ApiError(
            "VALIDATION_FAILED", "The command payload is not valid.", field_errors=fields
        ) from None


def _encode_cursor(parts: list[Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(parts, separators=(",", ":")).encode()).decode().rstrip("=")


def _decode_cursor(value: str) -> list[Any]:
    try:
        parsed = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise ApiError("CURSOR_INVALID", "The cursor is not valid.") from None
    if not isinstance(parsed, list):
        raise ApiError("CURSOR_INVALID", "The cursor is not valid.")
    return parsed


def _bad_filter(name: str) -> ApiError:
    return ApiError(
        "VALIDATION_FAILED",
        "A filter is not valid.",
        field_errors=[{"field": name, "code": "INVALID", "message": "The value is not valid."}],
    )


def _instant(name: str, value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise _bad_filter(name) from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class EventStreamResponse(StreamingResponse):
    media_type = "text/event-stream"


def _reply(outcome: Outcome) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if outcome.replayed:
        headers["Idempotent-Replayed"] = "true"
    return JSONResponse(outcome.body, status_code=outcome.status, headers=headers)


IdempotencyKey = Annotated[
    str, Header(alias="Idempotency-Key", min_length=8, max_length=200, pattern=KEY_PATTERN)
]
ErrorResponses = dict[int | str, dict[str, Any]]


def _errors(*codes: int) -> ErrorResponses:
    return {c: {"description": "Error envelope", "content": {"application/json": {}}} for c in codes}


def build_runs_router(auth: Authenticator, store: RunStore, hub: EventHub, reader: StreamReader) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    def caller_of(request: Request, identity: AuthenticatedIdentity) -> Caller:
        return Caller(identity.tenant_id, identity.principal_id, str(request.state.request_id))

    def require(identity: AuthenticatedIdentity, permission: str, resource: UUID | None = None) -> None:
        if not store.has_permission(identity.tenant_id, identity.principal_id, permission, resource):
            raise ApiError("FORBIDDEN", "The caller lacks the required permission.")

    # ---- API-040 -----------------------------------------------------------------------------------------
    @router.post(
        "/v1/runs",
        status_code=202,
        operation_id="api_040",
        summary="POST /v1/runs",
        responses=_errors(400, 401, 403, 404, 409, 422, 429, 500, 503),
    )
    def create_run(
        request: Request, identity: Identity, key: IdempotencyKey, body: RunCreate
    ) -> JSONResponse:
        require(identity, "run:create")
        return _reply(
            store.admit_run(
                caller_of(request, identity), key, body.model_dump(mode="python", exclude_none=True)
            )
        )

    # ---- API-041 -----------------------------------------------------------------------------------------
    @router.get(
        "/v1/runs",
        operation_id="api_041",
        summary="GET /v1/runs",
        responses=_errors(401, 403, 404, 429, 500, 503),
    )
    def list_runs(
        identity: Identity,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        cursor: str | None = None,
        status: str | None = None,
        contract_id: str | None = None,
        created_from: str | None = None,
        created_to: str | None = None,
        q: str | None = None,
    ) -> JSONResponse:
        require(identity, "run:read")
        if status is not None and status not in ALL_STATUSES:
            raise _bad_filter("status")
        try:
            contract = UUID(contract_id) if contract_id is not None else None
        except ValueError:
            raise _bad_filter("contract_id") from None
        after: tuple[datetime, UUID] | None = None
        if cursor is not None:
            parts = _decode_cursor(cursor)
            try:
                after = (datetime.fromisoformat(parts[0]), UUID(parts[1]))
            except (IndexError, ValueError, TypeError):
                raise ApiError("CURSOR_INVALID", "The cursor is not valid.") from None
        flt = RunFilter(
            status,
            contract,
            _instant("created_from", created_from),
            _instant("created_to", created_to),
            q[:200] if q else None,
        )
        items, nxt = store.list_runs(identity.tenant_id, limit, after, flt)
        next_cursor = _encode_cursor([nxt[0].isoformat(), str(nxt[1])]) if nxt else None
        return JSONResponse(
            {"items": items, "next_cursor": next_cursor}, headers={"Cache-Control": "no-store"}
        )

    # ---- API-042 -----------------------------------------------------------------------------------------
    @router.get(
        "/v1/runs/{id}",
        operation_id="api_042",
        summary="GET /v1/runs/{id}",
        responses=_errors(401, 403, 404, 429, 500, 503),
    )
    def get_run(id: UUID, identity: Identity) -> JSONResponse:  # noqa: A002
        require(identity, "run:read", id)
        run = store.get_run(identity.tenant_id, id)
        if run is None:
            raise ApiError("NOT_FOUND", "The run was not found.")
        return JSONResponse(run, headers={"Cache-Control": "no-store", "ETag": f'"{run["revision"]}"'})

    # ---- API-043 -----------------------------------------------------------------------------------------
    @router.post(
        "/v1/runs/{id}/commands",
        status_code=202,
        operation_id="api_043",
        summary="POST /v1/runs/{id}/commands",
        responses=_errors(400, 401, 403, 404, 409, 422, 429, 500, 503),
    )
    def create_command(
        request: Request,
        id: UUID,
        identity: Identity,
        key: IdempotencyKey,
        body: CommandCreate,  # noqa: A002
    ) -> JSONResponse:
        payload = _validated_payload(body.type, body.payload)
        return _reply(
            store.accept_command(
                caller_of(request, identity),
                id,
                key,
                f"POST /v1/runs/{id}/commands",
                body.type,
                body.expected_control_revision,
                payload,
            )
        )

    # ---- API-044 -----------------------------------------------------------------------------------------
    @router.post(
        "/v1/runs/{id}/cancel",
        status_code=202,
        operation_id="api_044",
        summary="POST /v1/runs/{id}/cancel",
        responses=_errors(400, 401, 403, 404, 409, 422, 429, 500, 503),
    )
    def cancel_run(
        request: Request,
        id: UUID,
        identity: Identity,
        key: IdempotencyKey,
        body: CancelBody,  # noqa: A002
    ) -> JSONResponse:
        payload = {"reason": body.reason} if body.reason is not None else {}
        return _reply(
            store.accept_command(
                caller_of(request, identity),
                id,
                key,
                f"POST /v1/runs/{id}/cancel",
                CommandType.CANCEL,
                body.expected_control_revision,
                payload,
            )
        )

    # ---- API-049 -----------------------------------------------------------------------------------------
    @router.get(
        "/v1/runs/{id}/commands",
        operation_id="api_049",
        summary="GET /v1/runs/{id}/commands",
        responses=_errors(401, 403, 404, 429, 500, 503),
    )
    def list_commands(
        id: UUID,
        identity: Identity,  # noqa: A002
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        cursor: str | None = None,
        state: str | None = None,
    ) -> JSONResponse:
        require(identity, "run:read", id)
        if state is not None and state not in COMMAND_STATES:
            raise _bad_filter("state")
        after: int | None = None
        if cursor is not None:
            parts = _decode_cursor(cursor)
            if len(parts) != 1 or not isinstance(parts[0], int) or parts[0] < 0:
                raise ApiError("CURSOR_INVALID", "The cursor is not valid.")
            after = parts[0]
        items, nxt = store.list_commands(identity.tenant_id, id, limit, after, state)
        return JSONResponse(
            {"items": items, "next_cursor": _encode_cursor([nxt]) if nxt is not None else None},
            headers={"Cache-Control": "no-store"},
        )

    # ---- API-045 -----------------------------------------------------------------------------------------
    @router.get(
        "/v1/runs/{id}/events",
        operation_id="api_045",
        summary="GET /v1/runs/{id}/events",
        response_class=EventStreamResponse,
        responses={
            200: {"description": "text/event-stream", "content": {"text/event-stream": {}}},
            **_errors(401, 403, 404, 409, 410, 429, 500, 503),
        },
    )
    async def run_events(
        request: Request,
        id: UUID,
        identity: Identity,  # noqa: A002
        after: str | None = None,
        last_event_id: Annotated[int | None, Header(alias="Last-Event-ID", ge=0)] = None,
    ) -> StreamingResponse:
        if last_event_id is not None:
            cursor = last_event_id
        elif after is not None:
            if not after.isdigit() or len(after) > 18:
                raise ApiError("CURSOR_INVALID", "The cursor is not valid.")
            cursor = int(after)
        else:
            cursor = 0
        await asyncio.to_thread(require, identity, "run:read", id)
        head = await asyncio.to_thread(reader.head, identity.tenant_id, id)
        if head is None:
            raise ApiError("NOT_FOUND", "The run was not found.")
        if cursor > head.last_event_sequence:
            raise ApiError("STREAM_CURSOR_AHEAD", "The cursor is ahead of the last committed event.")
        if cursor < head.retention_floor:
            raise ApiError("STREAM_CURSOR_EXPIRED", "The cursor is older than the retained events.")
        hub.reserve(identity.tenant_id, identity.principal_id)

        def recheck() -> None:
            """Session, membership and permission again (API-S-08). Raises when reading is not allowed."""
            renewed = auth.authenticate(request)
            if renewed.tenant_id != identity.tenant_id or renewed.principal_id != identity.principal_id:
                raise PermissionError("identity changed")
            if not store.has_permission(renewed.tenant_id, renewed.principal_id, "run:read", id):
                raise PermissionError("run:read revoked")

        session = StreamSession(hub, reader, identity.tenant_id, identity.principal_id, id, cursor, recheck)
        return StreamingResponse(
            event_stream(session),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    return router
