"""Liveness and readiness (API-001, API-002). No dependency detail and no secrets in either body."""

from collections.abc import Callable

from fastapi import APIRouter, Depends

from relayforge.api.problem import ApiError, request_id_header
from relayforge.api.schemas import HealthLive, HealthReady


def build_health_router(ready: Callable[[], bool]) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    @router.get(
        "/health/live", operation_id="api_001", summary="GET /health/live", response_model=HealthLive
    )
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @router.get(
        "/health/ready",
        operation_id="api_002",
        summary="GET /health/ready",
        response_model=HealthReady,
        responses={503: {"description": "Error envelope", "content": {"application/json": {}}}},
    )
    def readiness() -> dict[str, str]:
        if not ready():
            raise ApiError("SERVICE_UNAVAILABLE", "The service is not ready.")
        return {"status": "ready"}

    return router
