"""Connector and capability routes (API-010..API-017).

Secrets never pass through here: bodies and responses carry secret reference names only (API-C-16). Validation
is asynchronous (API-C-10): the 202 follows the durable commit of the report and the outbox row, and the
status route reports the outcome the ValidationWorkflow writes later.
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
from relayforge.api.schemas import LifecycleState, Page, Protocol, ReasonRequest
from relayforge.api.schemas_connectors import (
    Capability,
    Connector,
    ConnectorCreate,
    ConnectorDetail,
    ConnectorRevision,
    ConnectorRevisionCreate,
    ConnectorValidateRequest,
    ValidationAccepted,
    ValidationReport,
)
from relayforge.infrastructure.db.connector_store import ConnectorStore
from relayforge.infrastructure.identity.sessions import AuthenticatedIdentity

Limit = Annotated[int, Query(ge=1, le=200)]
Cursor = Annotated[str | None, Query(max_length=1000)]
READ = (401, 403, 404, 429, 500, 503)


def _dump(body: Any) -> dict[str, Any]:
    return body.model_dump(mode="json", exclude_none=True)  # type: ignore[no-any-return]


def build_connectors_router(auth: Authenticator, store: ConnectorStore) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    @router.get(
        "/v1/connectors",
        operation_id="api_010",
        summary="GET /v1/connectors",
        response_model=Page[Connector],
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def list_connectors(
        request: Request,
        identity: Identity,
        limit: Limit = 50,
        cursor: Cursor = None,
        protocol: Protocol | None = None,
        lifecycle_state: LifecycleState | None = None,
    ) -> dict[str, Any]:
        items, nxt = store.list_connectors(
            caller_of(request, identity), limit, time_cursor(cursor), protocol, lifecycle_state
        )
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.post(
        "/v1/connectors",
        status_code=201,
        operation_id="api_011",
        summary="POST /v1/connectors",
        response_model=Connector,
        response_model_exclude_unset=True,
        responses=errors(400, 401, 403, 404, 409, 422, 429, 500, 503),
    )
    def create_connector(
        request: Request, response: Response, identity: Identity, key: IdempotencyKey, body: ConnectorCreate
    ) -> dict[str, Any]:
        outcome = store.create_connector(caller_of(request, identity), key, _dump(body))
        return reply(outcome, response, revision=outcome.body["revision"])

    @router.get(
        "/v1/connectors/{id}",
        operation_id="api_012",
        summary="GET /v1/connectors/{id}",
        response_model=ConnectorDetail,
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def get_connector(
        request: Request,
        response: Response,
        id: UUID,  # noqa: A002
        identity: Identity,
    ) -> dict[str, Any]:
        detail = store.get_connector(caller_of(request, identity), id)
        response.headers["ETag"] = etag(detail["revision"])
        return detail

    @router.post(
        "/v1/connectors/{id}/revisions",
        status_code=201,
        operation_id="api_013",
        summary="POST /v1/connectors/{id}/revisions",
        response_model=ConnectorRevision,
        response_model_exclude_unset=True,
        responses=errors(400, 401, 403, 404, 409, 412, 422, 428, 429, 500, 503),
    )
    def create_revision(
        request: Request,
        response: Response,
        id: UUID,  # noqa: A002
        identity: Identity,
        key: IdempotencyKey,
        if_match: IfMatch,
        body: ConnectorRevisionCreate,
    ) -> dict[str, Any]:
        outcome = store.create_revision(
            caller_of(request, identity), id, key, expected_revision(if_match), _dump(body)
        )
        return reply(outcome, response)

    @router.post(
        "/v1/connectors/{id}/validate",
        status_code=202,
        operation_id="api_014",
        summary="POST /v1/connectors/{id}/validate",
        response_model=ValidationAccepted,
        responses=errors(400, 401, 403, 404, 409, 422, 429, 500, 503),
    )
    def validate_connector(
        request: Request,
        response: Response,
        id: UUID,  # noqa: A002
        identity: Identity,
        key: IdempotencyKey,
        body: ConnectorValidateRequest,
    ) -> dict[str, Any]:
        return reply(
            store.request_validation(caller_of(request, identity), id, key, body.revision_id), response
        )

    @router.post(
        "/v1/connectors/{id}/revisions/{revision_id}/revoke",
        operation_id="api_016",
        summary="POST /v1/connectors/{id}/revisions/{revision_id}/revoke",
        response_model=ConnectorRevision,
        response_model_exclude_unset=True,
        responses=errors(400, 401, 403, 404, 409, 412, 422, 428, 429, 500, 503),
    )
    def revoke_revision(
        request: Request,
        response: Response,
        id: UUID,  # noqa: A002
        revision_id: UUID,
        identity: Identity,
        key: IdempotencyKey,
        if_match: IfMatch,
        body: ReasonRequest,
    ) -> dict[str, Any]:
        outcome = store.revoke_revision(
            caller_of(request, identity), id, revision_id, key, expected_revision(if_match), body.reason
        )
        return reply(outcome, response)

    @router.get(
        "/v1/capabilities",
        operation_id="api_015",
        summary="GET /v1/capabilities",
        response_model=Page[Capability],
        responses=errors(*READ),
    )
    def list_capabilities(
        request: Request,
        identity: Identity,
        limit: Limit = 50,
        cursor: Cursor = None,
        connector_id: UUID | None = None,
        effect_class: Literal["READ", "WRITE"] | None = None,
    ) -> dict[str, Any]:
        items, nxt = store.list_capabilities(
            caller_of(request, identity), limit, time_cursor(cursor), connector_id, effect_class
        )
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.get(
        "/v1/connectors/{id}/validations/{validation_id}",
        operation_id="api_017",
        summary="GET /v1/connectors/{id}/validations/{validation_id}",
        response_model=ValidationReport,
        responses=errors(*READ),
    )
    def get_validation(
        request: Request,
        id: UUID,  # noqa: A002
        validation_id: UUID,
        identity: Identity,
    ) -> dict[str, Any]:
        return store.get_validation(caller_of(request, identity), id, validation_id)

    return router
