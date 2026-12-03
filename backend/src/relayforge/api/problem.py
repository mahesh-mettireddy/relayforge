"""Error envelope, request IDs and body limits for the whole API (API_CONTRACTS section 2, ERR catalogue).

Messages are fixed text. A failure never echoes a submitted value, a token, a query or a stack trace.
"""

import json
import logging
import re
import time
import uuid
from collections.abc import MutableMapping
from typing import Annotated, Any

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg import OperationalError
from psycopg_pool import PoolTimeout
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from relayforge.api.auth.errors import request_id
from relayforge.infrastructure.db.mutations import StoreError

log = logging.getLogger("relayforge.api")

REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
MAX_BODY_BYTES = 262_144
MAX_ARTIFACT_BYTES = 8 * 1024 * 1024  # the hard cap of one artifact. The workspace quota can only lower it.
UPLOAD_PATH = "/v1/artifacts"
MULTIPART_OVERHEAD_BYTES = 65_536

STATUS_FOR_CODE: dict[str, int] = {
    "VALIDATION_FAILED": 422,
    "BAD_REQUEST": 400,
    "IDEMPOTENCY_KEY_REQUIRED": 400,
    "CURSOR_INVALID": 400,
    "PAYLOAD_TOO_LARGE": 413,
    "UNSUPPORTED_MEDIA_TYPE": 415,
    "FORBIDDEN": 403,
    "PRIVACY_BLOCKED": 403,
    "MODE_FORBIDS_WRITE": 403,
    "NOT_FOUND": 404,
    "IDEMPOTENCY_KEY_REUSED": 409,
    "IDEMPOTENCY_IN_PROGRESS": 409,
    "REVISION_CONFLICT": 409,
    "RUN_TERMINAL": 409,
    "STATE_CONFLICT": 409,
    "DUPLICATE_NAME": 409,
    "MODEL_UNSUPPORTED": 422,
    "RECONCILIATION_NOT_ALLOWED": 409,
    "PRECONDITION_FAILED": 412,
    "PRECONDITION_REQUIRED": 428,
    "NOT_IMPLEMENTED": 501,
    "ACTIVATION_REQUIRED": 409,
    "ACTIVATION_STALE": 409,
    "ACTIVATION_EXPIRED": 409,
    "EVIDENCE_INCOMPLETE": 422,
    "CONNECTOR_NOT_VALIDATED": 409,
    "SELF_APPROVAL_FORBIDDEN": 403,
    "SELF_ATTESTATION_FORBIDDEN": 403,
    "APPROVAL_STALE": 409,
    "APPROVAL_EXPIRED": 409,
    "APPROVAL_NOT_PENDING": 409,
    "APPROVAL_HASH_MISMATCH": 409,
    "STREAM_CURSOR_AHEAD": 409,
    "STREAM_CURSOR_EXPIRED": 410,
    "BUDGET_CEILING_EXCEEDED": 422,
    "QUOTA_EXCEEDED": 429,
    "RATE_LIMITED": 429,
    "STREAM_LIMIT_EXCEEDED": 429,
    "INTERNAL_ERROR": 500,
    "OVERLOADED": 503,
    "SERVICE_UNAVAILABLE": 503,
}
RETRYABLE = frozenset(
    {
        "QUOTA_EXCEEDED",
        "RATE_LIMITED",
        "STREAM_LIMIT_EXCEEDED",
        "OVERLOADED",
        "SERVICE_UNAVAILABLE",
        "IDEMPOTENCY_IN_PROGRESS",
        "STREAM_CURSOR_AHEAD",
    }
)
RETRY_AFTER_SECONDS: dict[str, int] = {
    "IDEMPOTENCY_IN_PROGRESS": 1,
    "STREAM_CURSOR_AHEAD": 1,
    "STREAM_LIMIT_EXCEEDED": 5,
    "QUOTA_EXCEEDED": 30,
    "OVERLOADED": 1,
    "SERVICE_UNAVAILABLE": 5,
    "RATE_LIMITED": 1,
}


def request_id_header(
    x_request_id: Annotated[
        str | None, Header(alias="X-Request-ID", json_schema_extra={"pattern": "^[A-Za-z0-9._-]{1,64}$"})
    ] = None,
) -> None:
    """Documents the header in OpenAPI. The middleware reads it and replaces a malformed value."""


class ApiError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        field_errors: list[dict[str, str]] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        self.field_errors = field_errors or []


def envelope(
    request: Request,
    code: str,
    message: str,
    *,
    details: dict[str, Any] | None = None,
    field_errors: list[dict[str, str]] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {
        "code": code,
        "message": message,
        "request_id": request_id(request),
        "retryable": code in RETRYABLE,
    }
    if field_errors:
        body["field_errors"] = field_errors
    if details:
        body["details"] = details
    headers = {"Cache-Control": "no-store", "X-Request-ID": request_id(request)}
    if code in RETRY_AFTER_SECONDS:
        headers["Retry-After"] = str(RETRY_AFTER_SECONDS[code])
    return JSONResponse(body, status_code=STATUS_FOR_CODE[code], headers=headers)


def install_error_handlers(app: FastAPI) -> None:
    async def api_error(request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, ApiError | StoreError)  # noqa: S101
        return envelope(request, exc.code, exc.message, details=exc.details, field_errors=exc.field_errors)

    async def validation(request: Request, exc: Exception) -> JSONResponse:
        assert isinstance(exc, RequestValidationError)  # noqa: S101
        errors = exc.errors()
        for err in errors:
            loc = err.get("loc", ())
            if len(loc) == 2 and loc[0] == "header" and str(loc[1]).lower() == "idempotency-key":
                if err.get("type") == "missing":
                    return envelope(
                        request, "IDEMPOTENCY_KEY_REQUIRED", "The Idempotency-Key header is required."
                    )
                return envelope(request, "BAD_REQUEST", "The Idempotency-Key header is not valid.")
        for err in errors:
            loc = err.get("loc", ())
            if len(loc) == 2 and loc[0] == "header" and str(loc[1]).lower() == "if-match":
                return envelope(request, "PRECONDITION_REQUIRED", "The If-Match header is required.")
        for err in errors:
            loc = err.get("loc", ())
            if len(loc) == 2 and loc[0] == "header" and str(loc[1]).lower() == "last-event-id":
                return envelope(request, "CURSOR_INVALID", "The cursor is not valid.")
        fields = [
            {
                "field": ".".join(str(p) for p in err["loc"][1:])[:200] or str(err["loc"][0]),
                "code": str(err["type"]).upper().replace(".", "_")[:60],
                "message": "The value is not valid.",
            }
            for err in errors[:20]
        ]
        return envelope(request, "VALIDATION_FAILED", "The request is not valid.", field_errors=fields)

    async def unavailable(request: Request, exc: Exception) -> JSONResponse:
        log.warning("database unavailable: %s", type(exc).__name__)
        return envelope(request, "OVERLOADED", "The service is temporarily unavailable.")

    async def unexpected(request: Request, exc: Exception) -> JSONResponse:
        log.error(
            "unhandled error: %s", type(exc).__name__
        )  # the class only: a message may hold request data
        return envelope(request, "INTERNAL_ERROR", "An internal error occurred.")

    app.add_exception_handler(ApiError, api_error)
    app.add_exception_handler(StoreError, api_error)
    app.add_exception_handler(RequestValidationError, validation)
    app.add_exception_handler(PoolTimeout, unavailable)
    app.add_exception_handler(OperationalError, unavailable)
    app.add_exception_handler(Exception, unexpected)


class RequestContextMiddleware:
    """Assigns X-Request-ID, sets `Cache-Control: no-store` by default and bounds request bodies (413).

    Pure ASGI so it never buffers a response, which would break the event stream.
    """

    def __init__(self, app: ASGIApp, max_body_bytes: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.max_body = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        supplied = headers.get("x-request-id", "")
        rid = supplied if REQUEST_ID_PATTERN.match(supplied) else uuid.uuid4().hex
        state: MutableMapping[str, Any] = scope.setdefault("state", {})
        state["request_id"] = rid
        admission_started = (
            time.monotonic_ns() if scope["method"] == "POST" and scope.get("path") == "/v1/runs" else None
        )

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                names = {k.lower() for k, _ in message["headers"]}
                extra = [] if b"x-request-id" in names else [(b"x-request-id", rid.encode())]
                if b"cache-control" not in names:
                    extra.append((b"cache-control", b"no-store"))
                message = {**message, "headers": [*message["headers"], *extra]}
                if admission_started is not None:
                    # Admission ends at the response start after the store commits.
                    # The route is static and no caller-supplied value enters the log.
                    log.info(
                        "%s",
                        json.dumps({
                            "event": "run_admission",
                            "status_code": message["status"],
                            "duration_ms": (time.monotonic_ns() - admission_started) / 1_000_000,
                        }),
                    )
            await send(message)

        if scope["method"] in ("POST", "PUT", "PATCH"):
            limit = self.max_body
            if scope["method"] == "POST" and scope.get("path") == UPLOAD_PATH:
                # API-101 is the one route with a large body.
                limit = max(limit, MAX_ARTIFACT_BYTES + MULTIPART_OVERHEAD_BYTES)
            declared = headers.get("content-length")
            too_large = declared is not None and declared.isdigit() and int(declared) > limit
            body = b""
            more = not too_large
            while more:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                body += message.get("body", b"")
                more = message.get("more_body", False)
                if len(body) > limit:
                    too_large = True
                    break
            if too_large:
                response = JSONResponse(
                    {
                        "code": "PAYLOAD_TOO_LARGE",
                        "message": "The request body is too large.",
                        "request_id": rid,
                        "retryable": False,
                    },
                    status_code=413,
                    headers={"Cache-Control": "no-store"},
                )
                await response(scope, receive, send_with_headers)
                return
            replayed = False

            async def replay() -> Message:
                nonlocal replayed
                if not replayed:
                    replayed = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()

            await self.app(scope, replay, send_with_headers)
            return
        await self.app(scope, receive, send_with_headers)


def drop_default_validation_responses(app: FastAPI) -> None:
    """FastAPI adds a generic 422 to every operation with parameters. Our 422 is the ErrorEnvelope and is
    declared only where the contract has it, so the generated document stays comparable to the contract."""
    original = app.openapi

    def openapi() -> dict[str, Any]:
        schema = original()
        for item in schema.get("paths", {}).values():
            for op in item.values():
                response = op.get("responses", {}).get("422")
                if response is not None and "HTTPValidationError" in json.dumps(response):
                    del op["responses"]["422"]
        schemas = schema.get("components", {}).get("schemas", {})
        schemas.pop("HTTPValidationError", None)
        schemas.pop("ValidationError", None)
        return schema

    app.openapi = openapi  # type: ignore[method-assign]
