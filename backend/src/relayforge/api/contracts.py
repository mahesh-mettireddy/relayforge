"""Contract routes: list, create, detail, draft, revisions, diff, publish (API-020..API-028).

Authentication and CSRF come from the shared identity dependency. The store checks the permission first
(default deny), loads everything under the tenant's row level security and evaluates state and CAS after that
(API-C-14). Every mutation needs an Idempotency-Key, and draft and publish need `If-Match`.
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from relayforge.api.auth.router import Authenticator
from relayforge.api.common import (
    IdempotencyKey,
    IfMatch,
    caller_of,
    encode_cursor,
    errors,
    etag,
    expected_revision,
    int_cursor,
    next_time_cursor,
    reply,
    time_cursor,
)
from relayforge.api.problem import request_id_header
from relayforge.api.schemas import Page
from relayforge.api.schemas_contracts import (
    Contract,
    ContractCreate,
    ContractDiff,
    ContractDraft,
    ContractDraftCreate,
    ContractPublishRequest,
    ContractRevision,
    ContractRevisionSummary,
)
from relayforge.infrastructure.db.contract_store import ContractStore
from relayforge.infrastructure.identity.sessions import AuthenticatedIdentity

Limit = Annotated[int, Query(ge=1, le=200)]
Cursor = Annotated[str | None, Query(max_length=1000)]
READ = (401, 403, 404, 429, 500, 503)
WRITE = (400, 401, 403, 404, 409, 412, 422, 428, 429, 500, 503)


def build_contracts_router(auth: Authenticator, store: ContractStore) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    @router.get(
        "/v1/contracts",
        operation_id="api_020",
        summary="GET /v1/contracts",
        response_model=Page[Contract],
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def list_contracts(
        request: Request,
        identity: Identity,
        limit: Limit = 50,
        cursor: Cursor = None,
        q: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    ) -> dict[str, Any]:
        items, nxt = store.list_contracts(caller_of(request, identity), limit, time_cursor(cursor), q)
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.post(
        "/v1/contracts",
        status_code=201,
        operation_id="api_021",
        summary="POST /v1/contracts",
        response_model=Contract,
        response_model_exclude_unset=True,
        responses=errors(400, 401, 403, 404, 409, 422, 429, 500, 503),
    )
    def create_contract(
        request: Request, response: Response, identity: Identity, key: IdempotencyKey, body: ContractCreate
    ) -> dict[str, Any]:
        outcome = store.create_contract(
            caller_of(request, identity),
            key,
            body.name,
            body.draft.model_dump(mode="json", exclude_none=True),
        )
        return reply(outcome, response, revision=outcome.body["revision"])

    @router.get(
        "/v1/contracts/{id}",
        operation_id="api_027",
        summary="GET /v1/contracts/{id}",
        response_model=Contract,
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def get_contract(request: Request, response: Response, id: UUID, identity: Identity) -> dict[str, Any]:  # noqa: A002
        contract = store.get_contract(caller_of(request, identity), id)
        response.headers["ETag"] = etag(contract["revision"])
        return contract

    @router.get(
        "/v1/contracts/{id}/diff",
        operation_id="api_025",
        summary="GET /v1/contracts/{id}/diff",
        response_model=ContractDiff,
        response_model_exclude_unset=True,
        responses=errors(401, 403, 404, 422, 429, 500, 503),
    )
    def diff_contract(
        request: Request,
        id: UUID,  # noqa: A002
        identity: Identity,
        from_revision: Annotated[int, Query(alias="from", ge=1)],
        to_revision: Annotated[int, Query(alias="to", ge=1)],
    ) -> dict[str, Any]:
        return store.diff(caller_of(request, identity), id, from_revision, to_revision)

    @router.put(
        "/v1/contracts/{id}/draft",
        operation_id="api_022",
        summary="PUT /v1/contracts/{id}/draft",
        response_model=ContractRevision,
        response_model_exclude_unset=True,
        responses=errors(*WRITE, 501),
    )
    def update_draft(
        request: Request,
        response: Response,
        id: UUID,  # noqa: A002
        identity: Identity,
        key: IdempotencyKey,
        if_match: IfMatch,
        body: ContractDraft,
    ) -> dict[str, Any]:
        outcome = store.update_draft(
            caller_of(request, identity),
            id,
            key,
            expected_revision(if_match),
            body.model_dump(mode="json", exclude_none=True),
        )
        return reply(outcome, response, revision=outcome.body["revision"])

    @router.post(
        "/v1/contracts/{id}/draft",
        status_code=201,
        operation_id="api_028",
        summary="POST /v1/contracts/{id}/draft",
        response_model=ContractRevision,
        response_model_exclude_unset=True,
        responses=errors(*WRITE),
    )
    def create_draft(
        request: Request,
        response: Response,
        id: UUID,  # noqa: A002
        identity: Identity,
        key: IdempotencyKey,
        if_match: IfMatch,
        body: ContractDraftCreate,
    ) -> dict[str, Any]:
        outcome = store.create_draft(
            caller_of(request, identity), id, key, expected_revision(if_match), body.base_revision_id
        )
        return reply(outcome, response, revision=outcome.body["revision"])

    @router.post(
        "/v1/contracts/{id}/publish",
        status_code=201,
        operation_id="api_026",
        summary="POST /v1/contracts/{id}/publish",
        response_model=ContractRevision,
        response_model_exclude_unset=True,
        responses=errors(*WRITE),
    )
    def publish(
        request: Request,
        response: Response,
        id: UUID,  # noqa: A002
        identity: Identity,
        key: IdempotencyKey,
        if_match: IfMatch,
        body: ContractPublishRequest,
    ) -> dict[str, Any]:
        outcome = store.publish(
            caller_of(request, identity),
            id,
            key,
            expected_revision(if_match),
            body.draft_revision_id,
            body.expected_content_hash,
        )
        return reply(outcome, response, revision=outcome.body["revision"])

    @router.get(
        "/v1/contracts/{id}/revisions",
        operation_id="api_023",
        summary="GET /v1/contracts/{id}/revisions",
        response_model=Page[ContractRevisionSummary],
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def list_revisions(
        request: Request,
        id: UUID,  # noqa: A002
        identity: Identity,
        limit: Limit = 50,
        cursor: Cursor = None,
    ) -> dict[str, Any]:
        items, nxt = store.list_revisions(caller_of(request, identity), id, limit, int_cursor(cursor))
        return {"items": items, "next_cursor": encode_cursor([nxt]) if nxt is not None else None}

    @router.get(
        "/v1/contracts/{id}/revisions/{revision_id}",
        operation_id="api_024",
        summary="GET /v1/contracts/{id}/revisions/{revision_id}",
        response_model=ContractRevision,
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def get_revision(
        request: Request,
        response: Response,
        id: UUID,  # noqa: A002
        revision_id: UUID,
        identity: Identity,
    ) -> dict[str, Any]:
        revision = store.get_revision(caller_of(request, identity), id, revision_id)
        response.headers["ETag"] = etag(revision["revision"])
        return revision

    return router
