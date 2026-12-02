"""Liveness and readiness (API-001, API-002). No dependency detail and no secrets in either body."""

from collections.abc import Callable

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from relayforge.api.problem import ApiError, request_id_header


def build_health_router(ready: Callable[[], bool]) -> APIRouter:
    router = APIRouter(dependencies=[Depends(request_id_header)])

    @router.get("/health/live", operation_id="api_001", summary="GET /health/live")
    def live() -> JSONResponse:
        return JSONResponse({"status": "ok"}, headers={"Cache-Control": "no-store"})

    @router.get(
        "/health/ready",
        operation_id="api_002",
        summary="GET /health/ready",
        responses={503: {"description": "Error envelope", "content": {"application/json": {}}}},
    )
    def readiness() -> JSONResponse:
        if not ready():
            raise ApiError("SERVICE_UNAVAILABLE", "The service is not ready.")
        return JSONResponse({"status": "ready"}, headers={"Cache-Control": "no-store"})

    return router
