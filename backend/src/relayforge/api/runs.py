"""Run routes: admission, reads, commands and the event stream (API-040..API-045, API-049).

Every route authenticates first (cookie with CSRF for mutations, or bearer), then checks the named permission
against the caller's grants (default deny), then works inside the tenant resolved from the identity. A run of
another tenant is not visible under row level security and reads as 404 (INV-18).
"""

import asyncio
from typing import Annotated, Any, get_args
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import StreamingResponse

from relayforge.api.auth.router import Authenticator
from relayforge.api.common import (
    IdempotencyKey,
    bad_filter,
    caller_of,
    encode_cursor,
    errors,
    etag,
    instant,
    int_cursor,
    next_time_cursor,
    reply,
    time_cursor,
)
from relayforge.api.problem import ApiError, request_id_header
from relayforge.api.schemas import (
    CancelRequest,
    Command,
    CommandCreate,
    Page,
    Run,
    RunAccepted,
    RunCreate,
    RunStatus,
)
from relayforge.api.stream import EventHub, StreamSession, event_stream
from relayforge.domain.command import CommandType
from relayforge.infrastructure.db.run_store import RunFilter, RunStore
from relayforge.infrastructure.db.run_stream import StreamReader
from relayforge.infrastructure.identity.sessions import AuthenticatedIdentity

ALL_STATUSES = frozenset(get_args(RunStatus))
COMMAND_STATES = frozenset({"PERSISTED", "DELIVERED", "APPLIED", "REJECTED"})


class EventStreamResponse(StreamingResponse):
    media_type = "text/event-stream"


def build_runs_router(auth: Authenticator, store: RunStore, hub: EventHub, reader: StreamReader) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    def require(identity: AuthenticatedIdentity, permission: str, resource: UUID | None = None) -> None:
        if not store.has_permission(identity.tenant_id, identity.principal_id, permission, resource):
            raise ApiError("FORBIDDEN", "The caller lacks the required permission.")

    # ---- API-040 -----------------------------------------------------------------------------------------
    @router.post(
        "/v1/runs",
        status_code=202,
        operation_id="api_040",
        summary="POST /v1/runs",
        response_model=RunAccepted,
        responses=errors(400, 401, 403, 404, 409, 422, 429, 500, 503),
    )
    def create_run(
        request: Request, response: Response, identity: Identity, key: IdempotencyKey, body: RunCreate
    ) -> dict[str, Any]:
        require(identity, "run:create")
        return reply(
            store.admit_run(
                caller_of(request, identity), key, body.model_dump(mode="python", exclude_none=True)
            ),
            response,
        )

    # ---- API-041 -----------------------------------------------------------------------------------------
    @router.get(
        "/v1/runs",
        operation_id="api_041",
        summary="GET /v1/runs",
        response_model=Page[Run],
        responses=errors(401, 403, 404, 429, 500, 503),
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
    ) -> dict[str, Any]:
        require(identity, "run:read")
        if status is not None and status not in ALL_STATUSES:
            raise bad_filter("status")
        try:
            contract = UUID(contract_id) if contract_id is not None else None
        except ValueError:
            raise bad_filter("contract_id") from None
        after = time_cursor(cursor)
        flt = RunFilter(
            status,
            contract,
            instant("created_from", created_from),
            instant("created_to", created_to),
            q[:200] if q else None,
        )
        items, nxt = store.list_runs(identity.tenant_id, limit, after, flt)
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    # ---- API-042 -----------------------------------------------------------------------------------------
    @router.get(
        "/v1/runs/{id}",
        operation_id="api_042",
        summary="GET /v1/runs/{id}",
        response_model=Run,
        responses=errors(401, 403, 404, 429, 500, 503),
    )
    def get_run(id: UUID, response: Response, identity: Identity) -> dict[str, Any]:  # noqa: A002
        require(identity, "run:read", id)
        run = store.get_run(identity.tenant_id, id)
        if run is None:
            raise ApiError("NOT_FOUND", "The run was not found.")
        response.headers["ETag"] = etag(run["revision"])
        return run

    # ---- API-043 -----------------------------------------------------------------------------------------
    @router.post(
        "/v1/runs/{id}/commands",
        status_code=202,
        operation_id="api_043",
        summary="POST /v1/runs/{id}/commands",
        response_model=Command,
        responses=errors(400, 401, 403, 404, 409, 422, 429, 500, 503),
    )
    def create_command(
        request: Request,
        response: Response,
        id: UUID,
        identity: Identity,
        key: IdempotencyKey,
        body: CommandCreate,  # noqa: A002
    ) -> dict[str, Any]:
        payload = body.payload.model_dump(mode="json", exclude_none=True)
        return reply(
            store.accept_command(
                caller_of(request, identity),
                id,
                key,
                f"POST /v1/runs/{id}/commands",
                CommandType(body.type),
                body.expected_control_revision,
                payload,
            ),
            response,
        )

    # ---- API-044 -----------------------------------------------------------------------------------------
    @router.post(
        "/v1/runs/{id}/cancel",
        status_code=202,
        operation_id="api_044",
        summary="POST /v1/runs/{id}/cancel",
        response_model=Command,
        responses=errors(400, 401, 403, 404, 409, 422, 429, 500, 503),
    )
    def cancel_run(
        request: Request,
        response: Response,
        id: UUID,
        identity: Identity,
        key: IdempotencyKey,
        body: CancelRequest,  # noqa: A002
    ) -> dict[str, Any]:
        payload = {"reason": body.reason} if body.reason is not None else {}
        return reply(
            store.accept_command(
                caller_of(request, identity),
                id,
                key,
                f"POST /v1/runs/{id}/cancel",
                CommandType.CANCEL,
                body.expected_control_revision,
                payload,
            ),
            response,
        )

    # ---- API-049 -----------------------------------------------------------------------------------------
    @router.get(
        "/v1/runs/{id}/commands",
        operation_id="api_049",
        summary="GET /v1/runs/{id}/commands",
        response_model=Page[Command],
        responses=errors(401, 403, 404, 429, 500, 503),
    )
    def list_commands(
        id: UUID,
        identity: Identity,  # noqa: A002
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        cursor: str | None = None,
        state: str | None = None,
    ) -> dict[str, Any]:
        require(identity, "run:read", id)
        if state is not None and state not in COMMAND_STATES:
            raise bad_filter("state")
        after = int_cursor(cursor)
        items, nxt = store.list_commands(identity.tenant_id, id, limit, after, state)
        return {"items": items, "next_cursor": encode_cursor([nxt]) if nxt is not None else None}

    # ---- API-045 -----------------------------------------------------------------------------------------
    @router.get(
        "/v1/runs/{id}/events",
        operation_id="api_045",
        summary="GET /v1/runs/{id}/events",
        response_class=EventStreamResponse,
        responses={
            200: {"description": "text/event-stream", "content": {"text/event-stream": {}}},
            **errors(401, 403, 404, 409, 410, 429, 500, 503),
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
