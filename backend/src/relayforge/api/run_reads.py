"""Run read routes and the reconcile request: actions, context, artifacts (API-046..048) and API-055.

Every read checks its permission first (default deny) and reads inside the tenant resolved from the identity.
The reconcile request goes through a store that checks `action:reconcile`, claims the idempotency key,
compares the action revision and writes the audit row. It only records the request and queues the workflow.
It never changes the action itself (REC-03, INV-13).
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from relayforge.api.auth.router import Authenticator
from relayforge.api.common import (
    IdempotencyKey,
    IfMatch,
    bad_filter,
    caller_of,
    errors,
    expected_revision,
    next_time_cursor,
    reply,
    time_cursor,
)
from relayforge.api.problem import request_id_header
from relayforge.api.schemas import Page
from relayforge.api.schemas_run_reads import (
    ActionView,
    Artifact,
    ReconcileRequest,
    Reconciliation,
    RunContext,
)
from relayforge.infrastructure.db.artifact_store import ArtifactStore
from relayforge.infrastructure.db.run_read_store import ACTION_STATUSES, RunReadStore
from relayforge.infrastructure.identity.sessions import AuthenticatedIdentity

Limit = Annotated[int, Query(ge=1, le=200)]
Cursor = Annotated[str | None, Query(max_length=1000)]
READ = (401, 403, 404, 429, 500, 503)


def build_run_reads_router(auth: Authenticator, reads: RunReadStore, artifacts: ArtifactStore) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    @router.get(
        "/v1/runs/{id}/actions",
        operation_id="api_046",
        summary="GET /v1/runs/{id}/actions",
        response_model=Page[ActionView],
        responses=errors(*READ),
    )
    def list_actions(
        request: Request,
        id: UUID,  # noqa: A002
        identity: Identity,
        limit: Limit = 50,
        cursor: Cursor = None,
        status: Annotated[str | None, Query(pattern=r"^[A-Z_]{1,50}$")] = None,
    ) -> dict[str, Any]:
        if status is not None and status not in ACTION_STATUSES:
            raise bad_filter("status")
        items, nxt = reads.list_actions(caller_of(request, identity), id, limit, time_cursor(cursor), status)
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.get(
        "/v1/runs/{id}/context",
        operation_id="api_047",
        summary="GET /v1/runs/{id}/context",
        response_model=RunContext,
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def run_context(
        request: Request,
        response: Response,
        id: UUID,  # noqa: A002
        identity: Identity,
        step_id: UUID | None = None,
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        return reads.run_context(caller_of(request, identity), id, step_id)

    @router.get(
        "/v1/runs/{id}/artifacts",
        operation_id="api_048",
        summary="GET /v1/runs/{id}/artifacts",
        response_model=Page[Artifact],
        responses=errors(*READ),
    )
    def list_run_artifacts(
        request: Request,
        id: UUID,  # noqa: A002
        identity: Identity,
        limit: Limit = 50,
        cursor: Cursor = None,
    ) -> dict[str, Any]:
        items, nxt = artifacts.list_for_run(caller_of(request, identity), id, limit, time_cursor(cursor))
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.post(
        "/v1/actions/{id}/reconcile",
        status_code=202,
        operation_id="api_055",
        summary="POST /v1/actions/{id}/reconcile",
        response_model=Reconciliation,
        responses=errors(400, 401, 403, 404, 409, 412, 422, 428, 429, 500, 503),
    )
    def reconcile_action(
        request: Request,
        response: Response,
        id: UUID,  # noqa: A002
        identity: Identity,
        key: IdempotencyKey,
        if_match: IfMatch,
        body: ReconcileRequest,
    ) -> dict[str, Any]:
        outcome = reads.request_reconciliation(
            caller_of(request, identity),
            id,
            key,
            expected_revision(if_match),
            body.model_dump(mode="json", exclude_none=True),
        )
        return reply(outcome, response)

    return router
