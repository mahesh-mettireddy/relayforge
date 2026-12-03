"""Administration routes: memberships (API-110..112) and workspace settings (API-115, API-116).

A membership grants nothing by itself (SEC-11). Every mutation goes through a store that checks the permission
(default deny), claims the idempotency key, compares the revision where the contract says If-Match and writes
the audit row.
"""

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from relayforge.api.auth.router import Authenticator
from relayforge.api.common import (
    IdempotencyKey,
    IfMatch,
    caller_of,
    errors,
    etag,
    expected_revision,
    next_time_cursor,
    reply,
    time_cursor,
)
from relayforge.api.problem import request_id_header
from relayforge.api.schemas import Page
from relayforge.api.schemas_admin import (
    Membership,
    MembershipCreate,
    MembershipUpdate,
    WorkspaceSettings,
    WorkspaceSettingsUpdate,
)
from relayforge.infrastructure.db.admin_store import AdminStore
from relayforge.infrastructure.identity.sessions import AuthenticatedIdentity

READ = (401, 403, 404, 429, 500, 503)


def build_administration_router(auth: Authenticator, store: AdminStore) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    @router.get(
        "/v1/memberships",
        operation_id="api_110",
        summary="GET /v1/memberships",
        response_model=Page[Membership],
        responses=errors(*READ),
    )
    def list_memberships(
        request: Request,
        identity: Identity,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        cursor: Annotated[str | None, Query(max_length=1000)] = None,
        status: Literal["ACTIVE", "REVOKED"] | None = None,
    ) -> dict[str, Any]:
        items, nxt = store.list_memberships(caller_of(request, identity), limit, time_cursor(cursor), status)
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.post(
        "/v1/memberships",
        status_code=201,
        operation_id="api_111",
        summary="POST /v1/memberships",
        response_model=Membership,
        responses=errors(400, 401, 403, 404, 409, 422, 429, 500, 503),
    )
    def create_membership(
        request: Request, response: Response, identity: Identity, key: IdempotencyKey, body: MembershipCreate
    ) -> dict[str, Any]:
        outcome = store.create_membership(
            caller_of(request, identity), key, body.model_dump(mode="json", exclude_none=True)
        )
        return reply(outcome, response, revision=outcome.body["revision"])

    @router.patch(
        "/v1/memberships/{id}",
        operation_id="api_112",
        summary="PATCH /v1/memberships/{id}",
        response_model=Membership,
        responses=errors(400, 401, 403, 404, 412, 422, 428, 429, 500, 503),
    )
    def update_membership(
        request: Request,
        response: Response,
        id: UUID,  # noqa: A002
        identity: Identity,
        key: IdempotencyKey,
        if_match: IfMatch,
        body: MembershipUpdate,
    ) -> dict[str, Any]:
        outcome = store.update_membership(
            caller_of(request, identity),
            id,
            key,
            expected_revision(if_match),
            body.model_dump(mode="json", exclude_none=True),
        )
        return reply(outcome, response, revision=outcome.body["revision"])

    @router.get(
        "/v1/workspace-settings",
        operation_id="api_115",
        summary="GET /v1/workspace-settings",
        response_model=WorkspaceSettings,
        responses=errors(*READ),
    )
    def get_settings(request: Request, response: Response, identity: Identity) -> dict[str, Any]:
        settings = store.get_settings(caller_of(request, identity))
        response.headers["ETag"] = etag(settings["revision"])
        return settings

    @router.patch(
        "/v1/workspace-settings",
        operation_id="api_116",
        summary="PATCH /v1/workspace-settings",
        response_model=WorkspaceSettings,
        responses=errors(400, 401, 403, 404, 412, 422, 428, 429, 500, 503),
    )
    def update_settings(
        request: Request,
        response: Response,
        identity: Identity,
        key: IdempotencyKey,
        if_match: IfMatch,
        body: WorkspaceSettingsUpdate,
    ) -> dict[str, Any]:
        changes = body.model_dump(mode="json", exclude_unset=True)
        outcome = store.update_settings(
            caller_of(request, identity), key, expected_revision(if_match), changes
        )
        return reply(outcome, response, revision=outcome.body["revision"])

    return router
