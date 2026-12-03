"""Audit routes: query (API-090) and export requests (API-091, API-092).

A query writes its own `audit.queried` row. An export request is recorded and stays REQUESTED, then reads
as EXPIRED. No worker produces the file yet (see AuditStore), so no state claims progress that did not happen.
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from relayforge.api.auth.router import Authenticator
from relayforge.api.common import (
    IdempotencyKey,
    caller_of,
    errors,
    instant,
    next_time_cursor,
    reply,
    time_cursor,
)
from relayforge.api.problem import request_id_header
from relayforge.api.schemas import Page
from relayforge.api.schemas_audit import AuditEvent, AuditExport, AuditExportCreate
from relayforge.infrastructure.db.audit_store import AuditStore
from relayforge.infrastructure.identity.sessions import AuthenticatedIdentity

DATE_TIME = {"format": "date-time"}
READ = (401, 403, 404, 429, 500, 503)


def build_audit_router(auth: Authenticator, store: AuditStore) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    @router.get(
        "/v1/audit",
        operation_id="api_090",
        summary="GET /v1/audit",
        response_model=Page[AuditEvent],
        responses=errors(*READ),
    )
    def list_audit(
        request: Request,
        identity: Identity,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        cursor: Annotated[str | None, Query(max_length=1000)] = None,
        run_id: UUID | None = None,
        action_id: UUID | None = None,
        event_type: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
        from_: Annotated[str | None, Query(alias="from", json_schema_extra=DATE_TIME)] = None,
        to: Annotated[str | None, Query(json_schema_extra=DATE_TIME)] = None,
    ) -> dict[str, Any]:
        items, nxt = store.list_events(
            caller_of(request, identity),
            limit,
            time_cursor(cursor),
            run_id=run_id,
            action_id=action_id,
            event_type=event_type,
            created_from=instant("from", from_),
            created_to=instant("to", to),
        )
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.post(
        "/v1/audit/exports",
        status_code=202,
        operation_id="api_091",
        summary="POST /v1/audit/exports",
        response_model=AuditExport,
        response_model_exclude_unset=True,
        responses=errors(400, 401, 403, 404, 422, 429, 500, 503),
    )
    def create_export(
        request: Request, response: Response, identity: Identity, key: IdempotencyKey, body: AuditExportCreate
    ) -> dict[str, Any]:
        dumped = body.model_dump(mode="json", by_alias=True, exclude_none=True)
        outcome = store.create_export(caller_of(request, identity), key, dumped)
        return reply(outcome, response)

    @router.get(
        "/v1/audit/exports/{id}",
        operation_id="api_092",
        summary="GET /v1/audit/exports/{id}",
        response_model=AuditExport,
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def get_export(request: Request, id: UUID, identity: Identity) -> dict[str, Any]:  # noqa: A002
        return store.get_export(caller_of(request, identity), id)

    return router
