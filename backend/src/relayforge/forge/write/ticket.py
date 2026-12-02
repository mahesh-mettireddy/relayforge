"""Write adapter for the example ticket service (TASK-36, PORT-11), with its reconcile and verify reads.

Target contract (examples/financial-reconciliation): `POST /tickets` with a required `Idempotency-Key` is
idempotent (a replay of the same key and payload returns the first ticket, a different payload under the same
key is a 409), and `GET /tickets?idempotency_key=` finds the effect. The write token cannot read and the read
token cannot write (D-A21), so lookup and read-back use the read credential and are independent of the write
credential.

Classification (DSP-07). Nothing has left the process before the TCP (and TLS) connection is open, so any
failure up to that point is NOT_SENT. After the request is written the outcome is only known from a complete,
well formed answer: 200 and 201 are SUCCESS_REPORTED (verified later by read-back), 400, 401, 403, 409, 411,
413 and 415 are DEFINITIVE_FAILURE (the target refused). Everything else, including a timeout, a reset, a
redirect, a 5xx and an unparsable answer, is UNKNOWN and is reconciled, never retried here.

Egress is limited to the configured origin through the shared address policy, resolved on every call and
pinned to the checked address. Redirects are never followed. Credentials are resolved just in time, after the
claim.
"""

from __future__ import annotations

import asyncio
import http.client
import json
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlsplit

from relayforge.application.ports.secrets import SecretError, SecretResolver
from relayforge.application.ports.types import (
    DispatchOutcome,
    DispatchResult,
    ReconcileLookup,
    ReconcileOutcome,
    ReconcileResult,
    ValidationOutcome,
    VerificationOutcome,
    VerificationResult,
    VerifyRequest,
    WriteCall,
    WriteGuarantees,
)
from relayforge.domain.ids import TenantContext
from relayforge.forge.errors import Rejected
from relayforge.forge.netpolicy import EgressPolicy, resolve_checked
from relayforge.forge.rest.adapter import _PinnedHTTP, _PinnedHTTPS

TICKET_FIELDS = ("reference", "title", "body", "priority")
_REFUSED = frozenset({400, 401, 403, 409, 411, 413, 415})
_MAX_BODY = 16 * 1024  # the service accepts at most this much, so a bigger request can only be refused


class _NotSent(Exception):
    """Raised before any request byte could have left the process."""


class _Unreadable(Exception):
    """The answer is incomplete, too large or not the expected JSON."""


class TicketServiceAdapter:
    def __init__(
        self,
        base_url: str,
        write_token_ref: str,
        read_token_ref: str,
        secrets: SecretResolver,
        *,
        egress: EgressPolicy = EgressPolicy(),  # noqa: B008 (immutable)
        timeout_s: float = 5.0,
        max_response_bytes: int = 64 * 1024,
    ) -> None:
        url = urlsplit(base_url)
        if url.scheme not in ("https", "http") or not url.hostname or url.username or url.password:
            raise ValueError("base_url must be an http(s) origin without credentials")
        if url.scheme == "http" and not egress.allow_plain_http:
            raise ValueError("plain http requires an explicit egress policy decision")
        if url.path not in ("", "/") or url.query or url.fragment:
            raise ValueError("base_url is an origin only")
        if write_token_ref == read_token_ref:
            raise ValueError("the write and the read credential must be different secrets")
        self._https = url.scheme == "https"
        self._host = url.hostname
        self._port = url.port or (443 if self._https else 80)
        self._write_ref, self._read_ref = write_token_ref, read_token_ref
        self._secrets = secrets
        self._egress = egress
        self._timeout = timeout_s
        self._max = max_response_bytes

    # ------------------------------------------------------------------ PORT-11

    def guarantees(self) -> WriteGuarantees:
        return WriteGuarantees(idempotent=True, fencing=False, reconcile=True)

    @staticmethod
    def _payload_errors(arguments: Mapping[str, Any]) -> list[str]:
        errors = [f"unknown field {k}" for k in sorted(set(arguments) - set(TICKET_FIELDS))]
        errors += [
            f"{k} must be a string"
            for k in TICKET_FIELDS
            if k in arguments and not isinstance(arguments[k], str)
        ]
        if not isinstance(arguments.get("reference"), str) or not isinstance(arguments.get("title"), str):
            errors.append("reference and title are required")
        if not errors and len(json.dumps(dict(arguments))) > _MAX_BODY:
            errors.append("payload is too large")
        return errors

    async def validate(self, call: WriteCall) -> ValidationOutcome:
        errors = self._payload_errors(call.arguments)
        if not 8 <= len(call.idempotency_key) <= 200 or not call.idempotency_key.isascii():
            errors.append("idempotency key must be 8 to 200 printable ASCII characters")
        return ValidationOutcome(ok=not errors, errors=tuple(errors))

    # ------------------------------------------------------------------ HTTP

    def _token(self, ref: str) -> str:
        return self._secrets.resolve(ref).reveal()

    def _exchange(
        self, ip: str, method: str, path: str, token: str, body: bytes | None, headers: Mapping[str, str]
    ) -> tuple[int, Any]:
        """Returns (status, parsed JSON). Raises _NotSent before the request is written, OSError or
        http.client.HTTPException after it, and _Unreadable for an answer that cannot be trusted."""
        conn: http.client.HTTPConnection = (
            _PinnedHTTPS(self._host, self._port, ip, self._timeout)
            if self._https
            else _PinnedHTTP(self._host, self._port, ip, self._timeout)
        )
        try:
            try:
                conn.connect()
            except OSError as exc:
                raise _NotSent(type(exc).__name__) from exc
            deadline = time.monotonic() + self._timeout
            conn.request(method, path, body=body, headers={"Authorization": f"Bearer {token}", **headers})
            resp = conn.getresponse()
            chunks: list[bytes] = []
            size = 0
            while True:
                if time.monotonic() > deadline:
                    raise TimeoutError("response too slow")
                chunk = resp.read(8192)
                if not chunk:
                    break
                size += len(chunk)
                if size > self._max:
                    raise _Unreadable("response too large")
                chunks.append(chunk)
            if resp.status in (200, 201) and not (resp.getheader("Content-Type") or "").lower().startswith(
                "application/json"
            ):
                raise _Unreadable("unexpected content type")
            try:
                return resp.status, json.loads(b"".join(chunks) or b"null")
            except ValueError as exc:
                if resp.status in _REFUSED:
                    return resp.status, None  # the refusal itself is clear, its body does not matter
                raise _Unreadable("answer is not JSON") from exc
        finally:
            conn.close()

    async def _ip(self) -> str:
        return str((await resolve_checked(self._egress, self._host, self._port))[0])

    # ------------------------------------------------------------------ write

    async def dispatch(self, ctx: TenantContext, call: WriteCall) -> DispatchResult:
        try:
            if self._payload_errors(call.arguments):
                raise _NotSent("INVALID_ARGUMENTS")
            try:
                token = self._token(self._write_ref)
            except SecretError as exc:
                raise _NotSent("CREDENTIAL_UNAVAILABLE") from exc
            try:
                ip = await self._ip()
            except Rejected as exc:
                raise _NotSent("EGRESS_REFUSED") from exc
            body = json.dumps({k: call.arguments[k] for k in TICKET_FIELDS if k in call.arguments}).encode()
            status, answer = await asyncio.to_thread(
                self._exchange,
                ip,
                "POST",
                "/tickets",
                token,
                body,
                {"Content-Type": "application/json", "Idempotency-Key": call.idempotency_key},
            )
        except _NotSent as exc:
            return DispatchResult(
                DispatchOutcome.NOT_SENT,
                {"error_code": _code(str(exc)), "retryable": str(exc) != "INVALID_ARGUMENTS"},
            )
        except (OSError, http.client.HTTPException, _Unreadable):
            return DispatchResult(DispatchOutcome.UNKNOWN)  # the request left: the effect may exist
        if status in (200, 201) and isinstance(answer, dict) and isinstance(answer.get("id"), int):
            return DispatchResult(
                DispatchOutcome.SUCCESS_REPORTED,
                {"external_reference": str(answer["id"]), "replayed": status == 200},
            )
        if status in _REFUSED:
            return DispatchResult(
                DispatchOutcome.DEFINITIVE_FAILURE, {"error_code": f"HTTP_{status}", "retryable": False}
            )
        return DispatchResult(DispatchOutcome.UNKNOWN)

    # ------------------------------------------------------------------ reads (PORT-20 and PORT-34)

    async def _find(self, idempotency_key: str) -> list[dict[str, Any]] | None:
        """Tickets stored under the key, or None when the lookup could not be completed."""
        try:
            token = self._token(self._read_ref)
            ip = await self._ip()
            path = "/tickets?idempotency_key=" + quote(idempotency_key, safe="")
            status, answer = await asyncio.to_thread(self._exchange, ip, "GET", path, token, None, {})
        except (SecretError, Rejected, _NotSent, _Unreadable, OSError, http.client.HTTPException):
            return None
        items = answer.get("items") if status == 200 and isinstance(answer, dict) else None
        if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
            return None
        return items

    async def lookup(self, ctx: TenantContext, request: ReconcileLookup) -> ReconcileResult:
        items = await self._find(request.idempotency_key)
        if items is None:
            return ReconcileResult(ReconcileOutcome.INCONCLUSIVE)
        if not items:
            return ReconcileResult(ReconcileOutcome.ABSENT, {"lookup": "idempotency_key", "matches": 0})
        if len(items) > 1:  # the key is unique at the target: more than one match is not trustworthy
            return ReconcileResult(
                ReconcileOutcome.INCONCLUSIVE, {"lookup": "idempotency_key", "matches": len(items)}
            )
        return ReconcileResult(
            ReconcileOutcome.FOUND,
            {"lookup": "idempotency_key", "matches": 1, "external_reference": str(items[0].get("id"))},
        )

    async def verify(self, ctx: TenantContext, request: VerifyRequest) -> VerificationResult:
        """Independent read-back. The write was reported done, so a missing ticket is a discrepancy."""
        invariant = request.expected_invariant
        key, wanted = invariant.get("idempotency_key"), invariant.get("arguments")
        if not isinstance(key, str) or not isinstance(wanted, dict):
            return VerificationResult(VerificationOutcome.UNKNOWN, {"error": "BAD_INVARIANT"})
        items = await self._find(key)
        if items is None:
            return VerificationResult(VerificationOutcome.UNKNOWN, {"error": "READ_FAILED"})
        if len(items) != 1:
            return VerificationResult(VerificationOutcome.DISCREPANCY, {"matches": len(items)})
        item = items[0]
        diff = sorted(k for k in TICKET_FIELDS if k in wanted and item.get(k) != wanted[k])
        if diff:
            return VerificationResult(
                VerificationOutcome.DISCREPANCY, {"differs": diff, "ticket_id": item.get("id")}
            )
        return VerificationResult(VerificationOutcome.VERIFIED_SUCCESS, {"ticket_id": item.get("id")})


def _code(reason: str) -> str:
    return reason if reason.isupper() and reason.replace("_", "").isalnum() else "CONNECT_FAILED"
