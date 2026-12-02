"""Operations summary (API-093) and health detail (API-003).

Both are read-only and measured: the summary reports only figures this process can read, over the window it
states, and the health detail reports what the API process itself can probe. Neither returns a host name, a
credential or a stored value.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response

from relayforge.api.auth.router import Authenticator
from relayforge.api.common import caller_of, errors
from relayforge.api.problem import request_id_header
from relayforge.api.schemas_ops import HealthDetail, Operations
from relayforge.infrastructure.db.ops_store import OpsStore
from relayforge.infrastructure.identity.sessions import AuthenticatedIdentity

DEFAULT_WINDOW = "24h"


def build_operations_router(auth: Authenticator, store: OpsStore) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    def current(request: Request) -> AuthenticatedIdentity:
        return auth.authenticate(request)

    Identity = Annotated[AuthenticatedIdentity, Depends(current)]  # noqa: N806

    @router.get(
        "/health/detail",
        operation_id="api_003",
        summary="GET /health/detail",
        response_model=HealthDetail,
    )
    def health_detail(request: Request, identity: Identity) -> dict[str, Any]:
        return store.health_detail(caller_of(request, identity))

    @router.get(
        "/v1/operations",
        operation_id="api_093",
        summary="GET /v1/operations",
        response_model=Operations,
        responses=errors(401, 403, 404, 429, 500, 503),
    )
    def operations(
        request: Request,
        response: Response,
        identity: Identity,
        window: Annotated[str | None, Query(pattern=r"^[0-9]{1,4}[mhd]$")] = None,
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = "no-store"
        return store.operations(caller_of(request, identity), window or DEFAULT_WINDOW)

    return router
