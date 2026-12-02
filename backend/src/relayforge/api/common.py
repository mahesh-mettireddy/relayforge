"""Pieces shared by the route modules: header types, cursors, filters, error declarations, replies."""

import base64
import binascii
import json
import re
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import Header, Request, Response
from fastapi.responses import JSONResponse

from relayforge.api.problem import ApiError
from relayforge.infrastructure.db.mutations import Caller, Outcome
from relayforge.infrastructure.identity.sessions import AuthenticatedIdentity

KEY_PATTERN = r"^[\x20-\x7E]{8,200}$"
IdempotencyKey = Annotated[
    str, Header(alias="Idempotency-Key", min_length=8, max_length=200, pattern=KEY_PATTERN)
]
IfMatch = Annotated[str, Header(alias="If-Match")]
ErrorResponses = dict[int | str, dict[str, Any]]
_ETAG = re.compile(r'^"([0-9]{1,18})"$')


def errors(*codes: int) -> ErrorResponses:
    return {c: {"description": "Error envelope", "content": {"application/json": {}}} for c in codes}


def caller_of(request: Request, identity: AuthenticatedIdentity) -> Caller:
    return Caller(identity.tenant_id, identity.principal_id, str(request.state.request_id))


def encode_cursor(parts: list[Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps(parts, separators=(",", ":")).encode()).decode().rstrip("=")


def decode_cursor(value: str) -> list[Any]:
    try:
        parsed = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise ApiError("CURSOR_INVALID", "The cursor is not valid.") from None
    if not isinstance(parsed, list):
        raise ApiError("CURSOR_INVALID", "The cursor is not valid.")
    return parsed


def time_cursor(cursor: str | None) -> tuple[datetime, UUID] | None:
    """The (created_at, id) position of `(created_at DESC, id DESC)` lists."""
    if cursor is None:
        return None
    parts = decode_cursor(cursor)
    try:
        return datetime.fromisoformat(parts[0]), UUID(parts[1])
    except (IndexError, ValueError, TypeError):
        raise ApiError("CURSOR_INVALID", "The cursor is not valid.") from None


def int_cursor(cursor: str | None) -> int | None:
    """A position of an integer-ordered list (revision numbers)."""
    if cursor is None:
        return None
    parts = decode_cursor(cursor)
    if len(parts) != 1 or not isinstance(parts[0], int) or isinstance(parts[0], bool) or parts[0] < 0:
        raise ApiError("CURSOR_INVALID", "The cursor is not valid.")
    return parts[0]


def next_time_cursor(position: tuple[datetime, UUID] | None) -> str | None:
    return encode_cursor([position[0].isoformat(), str(position[1])]) if position else None


def bad_filter(name: str) -> ApiError:
    return ApiError(
        "VALIDATION_FAILED",
        "A filter is not valid.",
        field_errors=[{"field": name, "code": "INVALID", "message": "The value is not valid."}],
    )


def instant(name: str, value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise bad_filter(name) from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def expected_revision(header: str) -> int:
    """`If-Match: "<revision>"` (API-C-09). A weak or unquoted value is a malformed request."""
    match = _ETAG.match(header.strip())
    if match is None:
        raise ApiError("BAD_REQUEST", 'If-Match must be a quoted revision such as "8".')
    return int(match.group(1))


def etag(revision: int) -> str:
    return f'"{revision}"'


def reply(outcome: Outcome, response: Response, *, revision: int | None = None) -> dict[str, Any]:
    """Sets the status and the headers, returns the body for response_model validation."""
    response.status_code = outcome.status
    response.headers["Cache-Control"] = "no-store"
    if outcome.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    if revision is not None:
        response.headers["ETag"] = etag(revision)
    return outcome.body


def json_reply(body: dict[str, Any], status: int = 200, *, revision: int | None = None) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if revision is not None:
        headers["ETag"] = etag(revision)
    return JSONResponse(body, status_code=status, headers=headers)
