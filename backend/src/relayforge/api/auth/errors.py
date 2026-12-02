"""Error envelope for identity failures (API_CONTRACTS 2.1). Messages are fixed and safe."""
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from relayforge.infrastructure.identity.errors import AuthError


def request_id(request: Request) -> str:
    existing = getattr(request.state, "request_id", None)
    if isinstance(existing, str):
        return existing
    rid = uuid.uuid4().hex
    request.state.request_id = rid
    return rid


def envelope(request: Request, exc: AuthError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status,
        content={
            "code": exc.code, "message": exc.message, "request_id": request_id(request), "retryable": False,
        },
        headers={"Cache-Control": "no-store"},
    )


def install_error_handlers(app: FastAPI) -> None:
    async def handle(request: Request, exc: Exception) -> JSONResponse:
        if not isinstance(exc, AuthError):
            raise exc
        return envelope(request, exc)

    app.add_exception_handler(AuthError, handle)
