"""Governance routes: policies and privacy policies (API-034..037), approvals (API-050..053), evaluations
(API-060..064) and activations (API-070..072).

Every mutation goes through a store that checks the permission (default deny), claims the idempotency key,
compares the revision where the contract says If-Match, and writes the audit row. A cookie session also needs
the CSRF token and an allowed origin, which the auth layer enforces for every unsafe method before a
route runs.
"""

from typing import Annotated, Any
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
    instant,
    next_time_cursor,
    reply,
    time_cursor,
)
from relayforge.api.problem import request_id_header
from relayforge.api.schemas import Page, ReasonRequest
from relayforge.api.schemas_governance import (
    Activation,
    ActivationCreate,
    ActivationStatus,
    ApprovalDecisionRequest,
    ApprovalRevokeRequest,
    ApprovalView,
    EvalDataset,
    EvalDatasetCreate,
    EvalRun,
    EvalRunAccepted,
    EvalRunCreate,
    EvalRunSummary,
    EvalState,
    Policy,
    PolicyCreate,
    PrivacyPolicy,
    PrivacyPolicyCreate,
)
from relayforge.infrastructure.db.activation_api_store import ActivationApiStore
from relayforge.infrastructure.db.approval_api_store import ApprovalApiStore
from relayforge.infrastructure.db.eval_api_store import EvalApiStore
from relayforge.infrastructure.db.policy_store import PolicyStore, PrivacyStore
from relayforge.infrastructure.identity.sessions import AuthenticatedIdentity

Limit = Annotated[int, Query(ge=1, le=200)]
Cursor = Annotated[str | None, Query(max_length=1000)]
READ = (401, 403, 404, 429, 500, 503)
CREATE = (400, 401, 403, 404, 409, 422, 429, 500, 503)
CHANGE = (400, 401, 403, 404, 409, 412, 422, 428, 429, 500, 503)
DATE_TIME = {"format": "date-time"}


def _dump(body: Any) -> dict[str, Any]:
    return body.model_dump(mode="json", exclude_none=True)  # type: ignore[no-any-return]


def build_policies_router(auth: Authenticator, policies: PolicyStore, privacy: PrivacyStore) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    @router.get(
        "/v1/policies",
        operation_id="api_034",
        summary="GET /v1/policies",
        response_model=Page[Policy],
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def list_policies(
        request: Request,
        identity: Identity,
        limit: Limit = 50,
        cursor: Cursor = None,
        diff_from: Annotated[int | None, Query(ge=1)] = None,
    ) -> dict[str, Any]:
        items, nxt = policies.list_policies(
            caller_of(request, identity), limit, time_cursor(cursor), diff_from
        )
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.post(
        "/v1/policies",
        status_code=201,
        operation_id="api_035",
        summary="POST /v1/policies",
        response_model=Policy,
        response_model_exclude_unset=True,
        responses=errors(*CREATE),
    )
    def create_policy(
        request: Request, response: Response, identity: Identity, key: IdempotencyKey, body: PolicyCreate
    ) -> dict[str, Any]:
        return reply(policies.create_policy(caller_of(request, identity), key, _dump(body)), response)

    @router.get(
        "/v1/privacy-policies",
        operation_id="api_036",
        summary="GET /v1/privacy-policies",
        response_model=Page[PrivacyPolicy],
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def list_privacy(
        request: Request, identity: Identity, limit: Limit = 50, cursor: Cursor = None
    ) -> dict[str, Any]:
        items, nxt = privacy.list_privacy(caller_of(request, identity), limit, time_cursor(cursor))
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.post(
        "/v1/privacy-policies",
        status_code=201,
        operation_id="api_037",
        summary="POST /v1/privacy-policies",
        response_model=PrivacyPolicy,
        response_model_exclude_unset=True,
        responses=errors(*CREATE),
    )
    def create_privacy(
        request: Request,
        response: Response,
        identity: Identity,
        key: IdempotencyKey,
        body: PrivacyPolicyCreate,
    ) -> dict[str, Any]:
        return reply(privacy.create_privacy(caller_of(request, identity), key, _dump(body)), response)

    return router


def build_approvals_router(auth: Authenticator, store: ApprovalApiStore) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    @router.get(
        "/v1/approvals",
        operation_id="api_050",
        summary="GET /v1/approvals",
        response_model=Page[ApprovalView],
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def list_approvals(
        request: Request,
        identity: Identity,
        limit: Limit = 50,
        cursor: Cursor = None,
        status: Annotated[str | None, Query(pattern=r"^[A-Z_]{1,50}$")] = None,
        run_id: UUID | None = None,
        from_: Annotated[str | None, Query(alias="from", json_schema_extra=DATE_TIME)] = None,
        to: Annotated[str | None, Query(json_schema_extra=DATE_TIME)] = None,
    ) -> dict[str, Any]:
        items, nxt = store.list_approvals(
            caller_of(request, identity),
            limit,
            time_cursor(cursor),
            status,
            run_id,
            instant("from", from_),
            instant("to", to),
        )
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.get(
        "/v1/approvals/{id}",
        operation_id="api_051",
        summary="GET /v1/approvals/{id}",
        response_model=ApprovalView,
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def get_approval(
        request: Request,
        response: Response,
        id: UUID,
        identity: Identity,  # noqa: A002
    ) -> dict[str, Any]:
        view = store.get_approval(caller_of(request, identity), id)
        response.headers["ETag"] = etag(view["revision"])
        response.headers["Cache-Control"] = "no-store"
        return view

    @router.post(
        "/v1/approvals/{id}/decision",
        operation_id="api_052",
        summary="POST /v1/approvals/{id}/decision",
        response_model=ApprovalView,
        response_model_exclude_unset=True,
        responses=errors(*CHANGE),
    )
    def decide(
        request: Request,
        response: Response,
        id: UUID,
        identity: Identity,  # noqa: A002
        key: IdempotencyKey,
        if_match: IfMatch,
        body: ApprovalDecisionRequest,
    ) -> dict[str, Any]:
        outcome = store.decide(
            caller_of(request, identity), id, key, expected_revision(if_match), _dump(body)
        )
        return reply(outcome, response, revision=outcome.body["revision"])

    @router.post(
        "/v1/approvals/{id}/revoke",
        operation_id="api_053",
        summary="POST /v1/approvals/{id}/revoke",
        response_model=ApprovalView,
        response_model_exclude_unset=True,
        responses=errors(*CHANGE),
    )
    def revoke(
        request: Request,
        response: Response,
        id: UUID,
        identity: Identity,  # noqa: A002
        key: IdempotencyKey,
        if_match: IfMatch,
        body: ApprovalRevokeRequest,
    ) -> dict[str, Any]:
        outcome = store.revoke(
            caller_of(request, identity), id, key, expected_revision(if_match), body.reason
        )
        return reply(outcome, response, revision=outcome.body["revision"])

    return router


def build_evaluations_router(auth: Authenticator, store: EvalApiStore) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    @router.get(
        "/v1/eval-datasets",
        operation_id="api_060",
        summary="GET /v1/eval-datasets",
        response_model=Page[EvalDataset],
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def list_datasets(
        request: Request, identity: Identity, limit: Limit = 50, cursor: Cursor = None
    ) -> dict[str, Any]:
        items, nxt = store.list_datasets(caller_of(request, identity), limit, time_cursor(cursor))
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.post(
        "/v1/eval-datasets",
        status_code=201,
        operation_id="api_061",
        summary="POST /v1/eval-datasets",
        response_model=EvalDataset,
        response_model_exclude_unset=True,
        responses=errors(400, 401, 403, 404, 422, 429, 500, 503),
    )
    def create_dataset(
        request: Request, response: Response, identity: Identity, key: IdempotencyKey, body: EvalDatasetCreate
    ) -> dict[str, Any]:
        return reply(store.create_dataset(caller_of(request, identity), key, _dump(body)), response)

    @router.post(
        "/v1/eval-runs",
        status_code=202,
        operation_id="api_062",
        summary="POST /v1/eval-runs",
        response_model=EvalRunAccepted,
        response_model_exclude_unset=True,
        responses=errors(*CREATE),
    )
    def create_run(
        request: Request, response: Response, identity: Identity, key: IdempotencyKey, body: EvalRunCreate
    ) -> dict[str, Any]:
        return reply(store.create_run(caller_of(request, identity), key, _dump(body)), response)

    @router.get(
        "/v1/eval-runs",
        operation_id="api_063",
        summary="GET /v1/eval-runs",
        response_model=Page[EvalRunSummary],
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def list_runs(
        request: Request,
        identity: Identity,
        limit: Limit = 50,
        cursor: Cursor = None,
        dataset_id: UUID | None = None,
        state: EvalState | None = None,
    ) -> dict[str, Any]:
        items, nxt = store.list_runs(
            caller_of(request, identity), limit, time_cursor(cursor), dataset_id, state
        )
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.get(
        "/v1/eval-runs/{id}",
        operation_id="api_064",
        summary="GET /v1/eval-runs/{id}",
        response_model=EvalRun,
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def get_run(request: Request, response: Response, id: UUID, identity: Identity) -> dict[str, Any]:  # noqa: A002
        run = store.get_run(caller_of(request, identity), id)
        response.headers["ETag"] = etag(run["revision"])
        response.headers["Cache-Control"] = "no-store"
        return run

    return router


def build_activations_router(auth: Authenticator, store: ActivationApiStore) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    @router.get(
        "/v1/activations",
        operation_id="api_070",
        summary="GET /v1/activations",
        response_model=Page[Activation],
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def list_activations(
        request: Request,
        identity: Identity,
        limit: Limit = 50,
        cursor: Cursor = None,
        status: ActivationStatus | None = None,
        contract_id: UUID | None = None,
    ) -> dict[str, Any]:
        items, nxt = store.list_activations(
            caller_of(request, identity), limit, time_cursor(cursor), status, contract_id
        )
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.post(
        "/v1/activations",
        status_code=201,
        operation_id="api_071",
        summary="POST /v1/activations",
        response_model=Activation,
        response_model_exclude_unset=True,
        responses=errors(*CREATE),
    )
    def publish(
        request: Request, response: Response, identity: Identity, key: IdempotencyKey, body: ActivationCreate
    ) -> dict[str, Any]:
        outcome = store.publish(caller_of(request, identity), key, _dump(body))
        return reply(outcome, response, revision=outcome.body["revision"])

    @router.post(
        "/v1/activations/{id}/revoke",
        operation_id="api_072",
        summary="POST /v1/activations/{id}/revoke",
        response_model=Activation,
        response_model_exclude_unset=True,
        responses=errors(*CHANGE),
    )
    def revoke(
        request: Request,
        response: Response,
        id: UUID,
        identity: Identity,  # noqa: A002
        key: IdempotencyKey,
        if_match: IfMatch,
        body: ReasonRequest,
    ) -> dict[str, Any]:
        outcome = store.revoke(
            caller_of(request, identity), id, key, expected_revision(if_match), body.reason
        )
        return reply(outcome, response, revision=outcome.body["revision"])

    return router


__all__ = [
    "build_activations_router",
    "build_approvals_router",
    "build_evaluations_router",
    "build_policies_router",
]
