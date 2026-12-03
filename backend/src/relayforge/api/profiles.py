"""Model profile and prompt version routes (API-030..033).

Both resources are immutable versions. A mutation goes through a store that checks `profile:write` (default
deny), claims the idempotency key and writes the audit row. A profile names its secret by reference only.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response

from relayforge.api.auth.router import Authenticator
from relayforge.api.common import IdempotencyKey, caller_of, errors, next_time_cursor, reply, time_cursor
from relayforge.api.problem import request_id_header
from relayforge.api.schemas import Page
from relayforge.api.schemas_profiles import (
    ModelProfile,
    ModelProfileCreate,
    PromptVersion,
    PromptVersionCreate,
)
from relayforge.infrastructure.db.profile_store import ModelProfileStore, PromptVersionStore
from relayforge.infrastructure.identity.sessions import AuthenticatedIdentity

Limit = Annotated[int, Query(ge=1, le=200)]
Cursor = Annotated[str | None, Query(max_length=1000)]
READ = (401, 403, 404, 429, 500, 503)


def build_profiles_router(
    auth: Authenticator, profiles: ModelProfileStore, prompts: PromptVersionStore
) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    @router.get(
        "/v1/model-profiles",
        operation_id="api_030",
        summary="GET /v1/model-profiles",
        response_model=Page[ModelProfile],
        response_model_exclude_unset=True,
        responses=errors(*READ),
    )
    def list_model_profiles(
        request: Request, identity: Identity, limit: Limit = 50, cursor: Cursor = None
    ) -> dict[str, Any]:
        items, nxt = profiles.list_profiles(caller_of(request, identity), limit, time_cursor(cursor))
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.post(
        "/v1/model-profiles",
        status_code=201,
        operation_id="api_031",
        summary="POST /v1/model-profiles",
        response_model=ModelProfile,
        response_model_exclude_unset=True,
        responses=errors(400, 401, 403, 404, 409, 422, 429, 500, 503),
    )
    def create_model_profile(
        request: Request,
        response: Response,
        identity: Identity,
        key: IdempotencyKey,
        body: ModelProfileCreate,
    ) -> dict[str, Any]:
        dumped = body.model_dump(mode="json", exclude_none=True)
        return reply(profiles.create_profile(caller_of(request, identity), key, dumped), response)

    @router.get(
        "/v1/prompt-versions",
        operation_id="api_032",
        summary="GET /v1/prompt-versions",
        response_model=Page[PromptVersion],
        responses=errors(*READ),
    )
    def list_prompt_versions(
        request: Request, identity: Identity, limit: Limit = 50, cursor: Cursor = None
    ) -> dict[str, Any]:
        items, nxt = prompts.list_prompts(caller_of(request, identity), limit, time_cursor(cursor))
        return {"items": items, "next_cursor": next_time_cursor(nxt)}

    @router.post(
        "/v1/prompt-versions",
        status_code=201,
        operation_id="api_033",
        summary="POST /v1/prompt-versions",
        response_model=PromptVersion,
        responses=errors(400, 401, 403, 404, 409, 422, 429, 500, 503),
    )
    def create_prompt_version(
        request: Request,
        response: Response,
        identity: Identity,
        key: IdempotencyKey,
        body: PromptVersionCreate,
    ) -> dict[str, Any]:
        dumped = body.model_dump(mode="json", exclude_none=True)
        return reply(prompts.create_prompt(caller_of(request, identity), key, dumped), response)

    return router
