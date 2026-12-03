"""Feedback routes: submit, list, review (API-080..082).

The text is screened before it is stored (a hit is refused and never echoed), a reviewer other than the
submitter accepts or rejects it, and only accepted feedback is sanitized.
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
    expected_revision,
    next_time_cursor,
    reply,
    time_cursor,
)
from relayforge.api.problem import request_id_header
from relayforge.api.schemas import Page
from relayforge.api.schemas_feedback import Feedback, FeedbackCreate, FeedbackReview
from relayforge.infrastructure.db.feedback_store import FeedbackStore
from relayforge.infrastructure.identity.sessions import AuthenticatedIdentity


def build_feedback_router(auth: Authenticator, store: FeedbackStore) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    @router.post(
        "/v1/feedback",
        status_code=201,
        operation_id="api_080",
        summary="POST /v1/feedback",
        response_model=Feedback,
        responses=errors(400, 401, 403, 404, 422, 429, 500, 503),
    )
    def submit_feedback(
        request: Request, response: Response, identity: Identity, key: IdempotencyKey, body: FeedbackCreate
    ) -> dict[str, Any]:
        outcome = store.submit(
            caller_of(request, identity), key, body.model_dump(mode="json", exclude_none=True)
        )
        return reply(outcome, response, revision=outcome.body["revision"])

    @router.get(
        "/v1/feedback",
        operation_id="api_081",
        summary="GET /v1/feedback",
        response_model=Page[Feedback],
        responses=errors(401, 403, 404, 429, 500, 503),
    )
    def list_feedback(
        request: Request,
        identity: Identity,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        cursor: Annotated[str | None, Query(max_length=1000)] = None,
        review_state: Literal["PENDING", "ACCEPTED", "REJECTED"] | None = None,
    ) -> dict[str, Any]:
        items, nxt = store.list_feedback(
            caller_of(request, identity), limit, time_cursor(cursor), review_state
        )
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.post(
        "/v1/feedback/{id}/review",
        operation_id="api_082",
        summary="POST /v1/feedback/{id}/review",
        response_model=Feedback,
        responses=errors(400, 401, 403, 404, 409, 412, 422, 428, 429, 500, 503),
    )
    def review_feedback(
        request: Request,
        response: Response,
        id: UUID,  # noqa: A002
        identity: Identity,
        key: IdempotencyKey,
        if_match: IfMatch,
        body: FeedbackReview,
    ) -> dict[str, Any]:
        outcome = store.review(
            caller_of(request, identity),
            id,
            key,
            expected_revision(if_match),
            body.model_dump(mode="json", exclude_none=True),
        )
        return reply(outcome, response, revision=outcome.body["revision"])

    return router
