"""Client for the Pi gateway (PORT-04, SEC-91). Worker side only.

One POST to `/internal/v1/proposals` with a 60 second service token. The result is a typed ModelResult.
A failure is returned as a failure with unknown usage. Nothing is fabricated. A response that is not a well
formed typed failure becomes `GATEWAY_PROTOCOL_ERROR`, and a transport error becomes `GATEWAY_UNREACHABLE`.
Parsing a real proposal is TASK-26, so a response that claims a proposal is a protocol error here rather than
a guess. Usage is `actual` only when the gateway reports a number for it.
"""

from __future__ import annotations

import asyncio
import http.client
import json
import time
import uuid
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from relayforge.application.ports.types import ModelFailure, ModelRequest, ModelResult
from relayforge.domain.ids import TenantContext
from relayforge.domain.values import Usage, UsageState
from relayforge.infrastructure.service_tokens import issue_service_token

_MAX_RESPONSE_BYTES = 1_048_576
_HTTP_FAILURES = {
    401: ("SERVICE_AUTH_FAILED", False),
    403: ("SERVICE_AUTH_FAILED", False),
    413: ("GATEWAY_REQUEST_TOO_LARGE", False),
    422: ("GATEWAY_VALIDATION_FAILED", False),
    429: ("MODEL_RATE_LIMITED", True),
}
_FAILURE_CODES = frozenset(
    {
        "MODEL_UNSUPPORTED", "MODEL_OUTPUT_INVALID", "CONTEXT_BUDGET_EXCEEDED", "MODEL_TIMEOUT",
        "MODEL_UNAVAILABLE", "MODEL_RATE_LIMITED", "PROVIDER_ERROR",
    }
)  # fmt: skip


def unknown_usage() -> Usage:
    u = UsageState.UNKNOWN
    return Usage(None, u, None, u, None, None, u)


def _failure(code: str, retryable: bool) -> ModelResult:
    return ModelResult(usage=unknown_usage(), failure=ModelFailure(code, retryable))


def _usage(doc: Any) -> Usage:
    """Map the gateway usage object. Only a reported numeric value is `actual`, everything else is unknown."""

    def field(name: str) -> int | None:
        item = doc.get(name) if isinstance(doc, dict) else None
        if isinstance(item, dict) and item.get("state") == "ACTUAL":
            v = item.get("value")
            if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                return v
        return None

    tin, tout = field("input_tokens"), field("output_tokens")
    a, u = UsageState.ACTUAL, UsageState.UNKNOWN
    return Usage(tin, a if tin is not None else u, tout, a if tout is not None else u, None, None, u)


class PiGatewayClient:
    """Implements `relayforge.application.ports.core.ModelGateway`."""

    def __init__(
        self,
        base_url: str,
        secret: bytes,
        *,
        subject: str = "worker-1",
        issuer: str = "relayforge-worker",
        timeout_seconds: float = 30.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        parts = urlsplit(base_url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("gateway URL must be http(s)://host[:port]")
        self._scheme, self._host, self._port = parts.scheme, parts.hostname, parts.port
        self._secret, self._subject, self._issuer = secret, subject, issuer
        self._timeout, self._clock = timeout_seconds, clock

    async def propose(self, ctx: TenantContext, request: ModelRequest) -> ModelResult:
        body = json.dumps(request.envelope, separators=(",", ":")).encode("utf-8")
        token = issue_service_token(
            self._secret, subject=self._subject, issuer=self._issuer, jti=uuid.uuid4().hex,
            issued_at=int(self._clock()),
        )  # fmt: skip
        return await asyncio.to_thread(self._post, body, token)

    def _post(self, body: bytes, token: str) -> ModelResult:
        cls = http.client.HTTPSConnection if self._scheme == "https" else http.client.HTTPConnection
        conn = cls(self._host, self._port, timeout=self._timeout)
        try:
            conn.request(
                "POST", "/internal/v1/proposals", body=body,
                headers={"content-type": "application/json", "authorization": f"Bearer {token}"},
            )  # fmt: skip
            resp = conn.getresponse()
            raw = resp.read(_MAX_RESPONSE_BYTES + 1)
            status = resp.status
        except TimeoutError:
            return _failure("MODEL_TIMEOUT", True)
        except (OSError, http.client.HTTPException):
            return _failure("GATEWAY_UNREACHABLE", True)
        finally:
            conn.close()
        if status in _HTTP_FAILURES:
            return _failure(*_HTTP_FAILURES[status])
        if status != 200 or len(raw) > _MAX_RESPONSE_BYTES:
            return _failure("GATEWAY_PROTOCOL_ERROR", status >= 500)
        try:
            doc = json.loads(raw)
            failure = doc["failure"]
            if doc["status"] != "FAILED" or doc.get("proposal") is not None or not isinstance(failure, dict):
                return _failure("GATEWAY_PROTOCOL_ERROR", False)
            code, retryable = failure["code"], failure["retryable"]
            if code not in _FAILURE_CODES or not isinstance(retryable, bool):
                return _failure("GATEWAY_PROTOCOL_ERROR", False)
            return ModelResult(usage=_usage(doc.get("usage")), failure=ModelFailure(code, retryable))
        except (ValueError, KeyError, TypeError):
            return _failure("GATEWAY_PROTOCOL_ERROR", False)
