"""REST read adapter: fixed origin, GET only, named path templates, pinned checked address (SEC-81).

No redirects are followed. TLS certificates and host names are verified. The response must be JSON, bounded
in size and time, and only the declared fields are returned. The bearer token comes from a secret file and is
sent only to the configured origin.
"""

from __future__ import annotations

import asyncio
import http.client
import json
import re
import socket
import ssl
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

from relayforge.application.ports.secrets import SecretError, SecretResolver
from relayforge.application.ports.types import ReadCall, ReadResult, ValidationOutcome
from relayforge.domain.ids import TenantContext
from relayforge.forge.errors import Rejected, UpstreamError
from relayforge.forge.netpolicy import EgressPolicy, resolve_checked

_SEGMENT = re.compile(r"[A-Za-z0-9._-]{1,64}")
_TEMPLATE_PARAM = re.compile(r"\{(\w+)\}")


@dataclass(frozen=True)
class RestRequest:
    """`path` is a template such as `/tickets/{ticket_id}`. `fields` are the response fields returned."""

    name: str
    path: str
    params: Mapping[str, type]
    fields: Mapping[str, type]

    def __post_init__(self) -> None:
        if not self.path.startswith("/") or "?" in self.path or "#" in self.path:
            raise ValueError("path template is a plain absolute path")
        if set(_TEMPLATE_PARAM.findall(self.path)) != set(self.params):
            raise ValueError("template placeholders and params differ")
        if any(t not in (int, str) for t in self.params.values()) or not self.fields:
            raise ValueError("params are int or str, and fields are required")


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, ip: str, timeout: float) -> None:
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self) -> None:
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, ip: str, timeout: float) -> None:
        ctx = ssl.create_default_context()
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        super().__init__(host, port, timeout=timeout, context=ctx)
        self._ip = ip

    def connect(self) -> None:
        raw = socket.create_connection((self._ip, self.port), self.timeout)
        # Certificate and host name are verified against the original host name, not the pinned address.
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)  # type: ignore[attr-defined]


class RestReadAdapter:
    def __init__(
        self,
        base_url: str,
        token_ref: str,
        secrets: SecretResolver,
        requests: Sequence[RestRequest],
        *,
        egress: EgressPolicy = EgressPolicy(),  # noqa: B008 (immutable)
        timeout_s: float = 5.0,
        max_bytes: int = 64 * 1024,
    ) -> None:
        url = urlsplit(base_url)
        if url.scheme not in ("https", "http") or not url.hostname or url.username or url.password:
            raise ValueError("base_url must be an http(s) origin without credentials")
        if url.scheme == "http" and not egress.allow_plain_http:
            raise ValueError("plain http requires an explicit egress policy decision")
        if url.path not in ("", "/") or url.query or url.fragment:
            raise ValueError("base_url is an origin only")
        self._https = url.scheme == "https"
        self._host = url.hostname
        self._port = url.port or (443 if self._https else 80)
        self._token_ref = token_ref
        self._secrets = secrets
        self._requests = {r.name: r for r in requests}
        self._egress = egress
        self._timeout = timeout_s
        self._max_bytes = max_bytes

    def _path(self, call: ReadCall) -> tuple[RestRequest, str]:
        args = call.arguments
        if set(args) != {"request", "params"} or not isinstance(args["request"], str):
            raise Rejected("arguments are {request, params}")
        req = self._requests.get(args["request"])
        if req is None:
            raise Rejected("unknown request")
        params = args["params"]
        if not isinstance(params, Mapping) or set(params) != set(req.params):
            raise Rejected("bad parameters")
        values: dict[str, str] = {}
        for key, typ in req.params.items():
            v = params[key]
            if type(v) is not typ:
                raise Rejected(f"parameter {key} must be {typ.__name__}")
            if isinstance(v, int):
                if v < 0:
                    raise Rejected(f"parameter {key} must not be negative")
            elif not (isinstance(v, str) and _SEGMENT.fullmatch(v)):
                raise Rejected(f"parameter {key} has unsupported characters")
            values[key] = quote(str(v), safe="")
        return req, req.path.format(**values)

    async def validate_input(self, call: ReadCall) -> ValidationOutcome:
        try:
            self._path(call)
        except Rejected as exc:
            return ValidationOutcome(ok=False, errors=(str(exc),))
        return ValidationOutcome(ok=True)

    def _get(self, ip: str, path: str, token: str) -> bytes:
        deadline = time.monotonic() + self._timeout
        conn: http.client.HTTPConnection = (
            _PinnedHTTPS(self._host, self._port, ip, self._timeout)
            if self._https
            else _PinnedHTTP(self._host, self._port, ip, self._timeout)
        )
        try:
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            conn.request("GET", path, headers=headers)
            resp = conn.getresponse()
            if 300 <= resp.status < 400:
                raise Rejected("redirects are not followed")
            if resp.status != 200:
                raise UpstreamError(f"source answered {resp.status}", code=f"HTTP_{resp.status}")
            if not (resp.getheader("Content-Type") or "").lower().startswith("application/json"):
                raise UpstreamError("unexpected content type", code="BAD_RESPONSE")
            chunks: list[bytes] = []
            size = 0
            while True:
                if time.monotonic() > deadline:
                    raise UpstreamError("response too slow", code="TIMEOUT")
                chunk = resp.read(8192)
                if not chunk:
                    break
                size += len(chunk)
                if size > self._max_bytes:
                    raise Rejected("response too large")
                chunks.append(chunk)
            return b"".join(chunks)
        except (OSError, http.client.HTTPException) as exc:
            code = "TIMEOUT" if isinstance(exc, TimeoutError) else "CONNECTION"
            raise UpstreamError(f"source unreachable: {type(exc).__name__}", code=code) from exc
        finally:
            conn.close()

    async def read(self, ctx: TenantContext, call: ReadCall) -> ReadResult:
        req, path = self._path(call)
        try:
            token = self._secrets.resolve(self._token_ref).reveal()
        except SecretError as exc:
            raise UpstreamError("credential unavailable", code="CREDENTIAL_UNAVAILABLE") from exc
        addrs = await resolve_checked(self._egress, self._host, self._port)  # re-resolved on every call
        raw = await asyncio.to_thread(self._get, str(addrs[0]), path, token)
        try:
            body: Any = json.loads(raw)
        except ValueError as exc:
            raise UpstreamError("response is not JSON", code="BAD_RESPONSE") from exc
        if not isinstance(body, dict):
            raise UpstreamError("response schema violation", code="BAD_RESPONSE")
        out: dict[str, Any] = {}
        for field, typ in req.fields.items():
            value = body.get(field)
            if type(value) is not typ:
                raise UpstreamError("response schema violation", code="BAD_RESPONSE")
            out[field] = value
        return ReadResult(data=out, resource_version=None, truncated=False, provenance=(f"rest:{req.name}",))
