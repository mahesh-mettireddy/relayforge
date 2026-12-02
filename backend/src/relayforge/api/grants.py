"""Grant routes: list, create, revoke (API-113, API-114, API-117)."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from relayforge.api.auth.router import Authenticator
from relayforge.api.common import (
    IdempotencyKey,
    IfMatch,
    caller_of,
    errors,
    expected_revision,
    next_time_cursor,
    reply,
    time_cursor,
)
from relayforge.api.problem import request_id_header
from relayforge.api.schemas import Page, ReasonRequest
from relayforge.api.schemas_grants import Grant, GrantCreate
from relayforge.infrastructure.db.grant_store import GrantStore
from relayforge.infrastructure.identity.sessions import AuthenticatedIdentity


def build_grants_router(auth: Authenticator, store: GrantStore) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    @router.get(
        "/v1/grants",
        operation_id="api_113",
        summary="GET /v1/grants",
        response_model=Page[Grant],
        responses=errors(401, 403, 404, 429, 500, 503),
    )
    def list_grants(
        request: Request,
        identity: Identity,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        cursor: Annotated[str | None, Query(max_length=1000)] = None,
        principal_id: UUID | None = None,
    ) -> dict[str, Any]:
        items, nxt = store.list_grants(caller_of(request, identity), limit, time_cursor(cursor), principal_id)
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.post(
        "/v1/grants",
        status_code=201,
        operation_id="api_114",
        summary="POST /v1/grants",
        response_model=Grant,
        responses=errors(400, 401, 403, 404, 422, 429, 500, 503),
    )
    def create_grant(
        request: Request, response: Response, identity: Identity, key: IdempotencyKey, body: GrantCreate
    ) -> dict[str, Any]:
        outcome = store.create_grant(
            caller_of(request, identity), key, body.model_dump(mode="json", exclude_none=True)
        )
        return reply(outcome, response, revision=outcome.body["revision"])

    @router.post(
        "/v1/grants/{id}/revoke",
        operation_id="api_117",
        summary="POST /v1/grants/{id}/revoke",
        response_model=Grant,
        responses=errors(400, 401, 403, 404, 409, 412, 422, 428, 429, 500, 503),
    )
    def revoke_grant(
        request: Request,
        response: Response,
        id: UUID,  # noqa: A002
        identity: Identity,
        key: IdempotencyKey,
        if_match: IfMatch,
        body: ReasonRequest,
    ) -> dict[str, Any]:
        outcome = store.revoke_grant(
            caller_of(request, identity), id, key, expected_revision(if_match), body.reason
        )
        return reply(outcome, response, revision=outcome.body["revision"])

    return router
