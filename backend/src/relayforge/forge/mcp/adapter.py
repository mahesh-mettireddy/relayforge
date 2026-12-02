"""MCP read adapter (SEC-82): streamable HTTP, tool allowlist with pinned descriptor hash, bounded result.

Only tools listed in `allow` with a matching descriptor hash are called. A changed name, description or input
schema (descriptor drift) is rejected. No sampling, roots or elicitation callbacks are installed, so a server
cannot ask the client to act. The bearer token comes from a secret file. The connection uses the shared egress
policy: every resolved address is checked and the connection goes to the checked address.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

import anyio
import httpcore
import httpx
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import McpError

from relayforge.application.ports.secrets import SecretError, SecretResolver
from relayforge.application.ports.types import ReadCall, ReadResult, ValidationOutcome
from relayforge.domain.ids import TenantContext
from relayforge.forge.errors import Rejected, UpstreamError
from relayforge.forge.netpolicy import EgressPolicy, resolve_checked

_JSON_TYPES: dict[str, type | tuple[type, ...]] = {
    "string": str, "integer": int, "number": (int, float), "boolean": bool,
}


def descriptor_hash(tool: types.Tool) -> str:
    d = {"name": tool.name, "description": tool.description, "schema": tool.inputSchema}
    return hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()


class _CheckedBackend(httpcore.AsyncNetworkBackend):
    """Resolves and checks the destination on every new connection, then connects to the checked address."""

    def __init__(self, policy: EgressPolicy) -> None:
        self._policy = policy
        self._inner = httpcore.AnyIOBackend()

    async def connect_tcp(  # type: ignore[no-untyped-def]
        self, host, port, timeout=None, local_address=None, socket_options=None  # noqa: ASYNC109
    ):
        addrs = await resolve_checked(self._policy, host, port)
        return await self._inner.connect_tcp(
            str(addrs[0]), port, timeout=timeout, local_address=local_address, socket_options=socket_options
        )

    async def connect_unix_socket(self, *a: Any, **k: Any) -> Any:
        raise Rejected("unix sockets are not allowed")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def _http_client(policy: EgressPolicy, token: str, timeout_s: float) -> httpx.AsyncClient:
    transport = httpx.AsyncHTTPTransport()
    pool = transport._pool  # noqa: SLF001 (httpx exposes no network-backend option)
    if not hasattr(pool, "_network_backend"):
        raise RuntimeError("httpx internals changed: cannot install the egress check")
    pool._network_backend = _CheckedBackend(policy)  # noqa: SLF001
    return httpx.AsyncClient(
        transport=transport,
        headers={"Authorization": f"Bearer {token}"},
        timeout=httpx.Timeout(timeout_s),
        follow_redirects=False,
        trust_env=False,  # no proxy or netrc from the environment
    )


def _check_args(schema: Mapping[str, Any], args: Mapping[str, Any]) -> None:
    props: Mapping[str, Any] = schema.get("properties", {})
    if set(args) - set(props) or set(schema.get("required", ())) - set(args):
        raise Rejected("arguments do not match the tool schema")
    for key, value in args.items():
        want = _JSON_TYPES.get(props[key].get("type", ""))
        if want is None or not isinstance(value, want) or (want is not bool and isinstance(value, bool)):
            raise Rejected(f"argument {key} does not match the tool schema")


def _leaves(group: BaseExceptionGroup[Any]) -> list[BaseException]:
    out: list[BaseException] = []
    for exc in group.exceptions:
        out.extend(_leaves(exc) if isinstance(exc, BaseExceptionGroup) else [exc])
    return out


class McpReadAdapter:
    def __init__(
        self,
        url: str,
        token_ref: str,
        secrets: SecretResolver,
        allow: Mapping[str, str],
        *,
        egress: EgressPolicy = EgressPolicy(),  # noqa: B008 (immutable)
        timeout_s: float = 10.0,
        max_result_bytes: int = 16 * 1024,
    ) -> None:
        if not url.startswith("https://") and not (egress.allow_plain_http and url.startswith("http://")):
            raise ValueError("https is required unless the egress policy allows plain http")
        if not allow:
            raise ValueError("an empty tool allowlist reaches nothing")
        self._url, self._token_ref, self._secrets = url, token_ref, secrets
        self._allow = dict(allow)
        self._egress = egress
        self._timeout = timeout_s
        self._max = max_result_bytes

    def _parse(self, call: ReadCall) -> tuple[str, Mapping[str, Any]]:
        args = call.arguments
        tool, params = args.get("tool"), args.get("arguments")
        if set(args) != {"tool", "arguments"} or not isinstance(tool, str) or not isinstance(params, Mapping):
            raise Rejected("arguments are {tool, arguments}")
        if tool not in self._allow:
            raise Rejected("tool is not allowlisted")
        return tool, params

    async def validate_input(self, call: ReadCall) -> ValidationOutcome:
        try:
            self._parse(call)
        except Rejected as exc:
            return ValidationOutcome(ok=False, errors=(str(exc),))
        return ValidationOutcome(ok=True)

    async def read(self, ctx: TenantContext, call: ReadCall) -> ReadResult:
        tool, params = self._parse(call)
        try:
            token = self._secrets.resolve(self._token_ref).reveal()
        except SecretError as exc:
            raise UpstreamError("credential unavailable", code="CREDENTIAL_UNAVAILABLE") from exc
        try:
            with anyio.fail_after(self._timeout):
                return await self._call(tool, params, token)
        except TimeoutError as exc:
            raise UpstreamError("mcp call timed out", code="TIMEOUT") from exc
        except ExceptionGroup as group:  # the SDK runs its transport in task groups
            leaves = _leaves(group)
            forge = next((e for e in leaves if isinstance(e, Rejected | UpstreamError)), None)
            if forge is not None:
                raise forge from None
            if any(isinstance(e, TimeoutError) for e in leaves):
                raise UpstreamError("mcp call timed out", code="TIMEOUT") from group
            names = ",".join(sorted({type(e).__name__ for e in leaves}))
            raise UpstreamError(f"mcp source failed: {names}", code="MCP_ERROR") from group
        except (httpx.HTTPError, McpError, OSError) as exc:
            raise UpstreamError(f"mcp source failed: {type(exc).__name__}", code="MCP_ERROR") from exc

    async def _call(self, tool: str, params: Mapping[str, Any], token: str) -> ReadResult:
        # Errors found inside the session are raised after the SDK contexts have closed cleanly.
        problem: Exception | None = None
        res: types.CallToolResult | None = None
        async with (
            _http_client(self._egress, token, self._timeout) as client,
            streamable_http_client(self._url, http_client=client) as (read, write, _),
            ClientSession(read, write) as session,  # no sampling, roots or elicitation callbacks
        ):
            await session.initialize()
            listed = {t.name: t for t in (await session.list_tools()).tools}
            found = listed.get(tool)
            if found is None or descriptor_hash(found) != self._allow[tool]:
                problem = Rejected("tool descriptor drift")
            else:
                try:
                    _check_args(found.inputSchema, params)
                except Rejected as exc:
                    problem = exc
                else:
                    res = await session.call_tool(tool, dict(params))
        if problem is not None:
            raise problem
        if res is None:
            raise UpstreamError("no tool result", code="MCP_ERROR")
        if res.isError:
            raise UpstreamError("tool reported an error", code="TOOL_ERROR")
        data: dict[str, Any]
        if isinstance(res.structuredContent, dict):
            data = dict(res.structuredContent)
        else:
            data = {"text": "".join(c.text for c in res.content if isinstance(c, types.TextContent))}
        if len(json.dumps(data).encode()) > self._max:
            raise Rejected("result too large")
        return ReadResult(data=data, resource_version=None, truncated=False, provenance=(f"mcp:{tool}",))
