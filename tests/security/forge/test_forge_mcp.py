"""SEC-82: MCP read adapter against the real example MCP server (streamable HTTP, bearer token)."""

from __future__ import annotations

import uuid
from pathlib import Path

import httpx
import pytest
from forgeutil import TENANT_A, McpServer, ctx_for, write_secret
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from relayforge.application.ports.types import ReadCall
from relayforge.forge.errors import Rejected, UpstreamError
from relayforge.forge.mcp import McpReadAdapter, descriptor_hash
from relayforge.forge.netpolicy import EgressPolicy
from relayforge.infrastructure.credentials import FileSecretResolver

LOOPBACK = EgressPolicy.of("127.0.0.0/8", allow_plain_http=True)
ARGS = {"base": "EUR", "quote": "USD", "rate_date": "2026-11-30"}


def call(tool: str = "get_reference_rate", arguments: object = ARGS) -> ReadCall:
    return ReadCall(uuid.uuid4(), 1, {"tool": tool, "arguments": arguments}, 1)  # type: ignore[arg-type]


async def pinned(server: McpServer) -> str:
    """The reviewed descriptor hash. A real deployment stores it when the connector revision is validated."""
    async with (
        httpx.AsyncClient(headers={"Authorization": f"Bearer {server.token}"}) as client,
        streamable_http_client(server.url, http_client=client) as (r, w, _),
        ClientSession(r, w) as s,
    ):
        await s.initialize()
        tools = {t.name: t for t in (await s.list_tools()).tools}
    return descriptor_hash(tools["get_reference_rate"])


async def test_allowlisted_tool_with_pinned_descriptor(mcp_server: McpServer, secrets_resolver: FileSecretResolver) -> None:
    a = McpReadAdapter(mcp_server.url, mcp_server.token_ref, secrets_resolver,
                       {"get_reference_rate": await pinned(mcp_server)}, egress=LOOPBACK)
    res = await a.read(ctx_for(TENANT_A), call())
    assert res.data["rate"] == "1.0842" and res.provenance == ("mcp:get_reference_rate",)


async def test_descriptor_drift_is_rejected(mcp_server: McpServer, secrets_resolver: FileSecretResolver) -> None:
    a = McpReadAdapter(mcp_server.url, mcp_server.token_ref, secrets_resolver, {"get_reference_rate": "0" * 64}, egress=LOOPBACK)
    with pytest.raises(Rejected, match="drift"):
        await a.read(ctx_for(TENANT_A), call())


async def test_tools_outside_the_allowlist_are_rejected(mcp_server: McpServer, secrets_resolver: FileSecretResolver) -> None:
    a = McpReadAdapter(mcp_server.url, mcp_server.token_ref, secrets_resolver,
                       {"get_reference_rate": await pinned(mcp_server)}, egress=LOOPBACK)
    assert not (await a.validate_input(call("delete_everything", {}))).ok
    with pytest.raises(Rejected):
        await a.read(ctx_for(TENANT_A), call("delete_everything", {}))
    assert not (await a.validate_input(ReadCall(uuid.uuid4(), 1, {"tool": "get_reference_rate"}, 1))).ok  # type: ignore[arg-type]


async def test_arguments_must_match_the_pinned_schema(mcp_server: McpServer, secrets_resolver: FileSecretResolver) -> None:
    a = McpReadAdapter(mcp_server.url, mcp_server.token_ref, secrets_resolver,
                       {"get_reference_rate": await pinned(mcp_server)}, egress=LOOPBACK)
    for bad in ({"base": "EUR"}, {**ARGS, "extra": "x"}, {**ARGS, "base": 5}):
        with pytest.raises(Rejected):
            await a.read(ctx_for(TENANT_A), call(arguments=bad))


async def test_tool_error_is_typed_and_bounded(mcp_server: McpServer, secrets_resolver: FileSecretResolver) -> None:
    h = await pinned(mcp_server)
    a = McpReadAdapter(mcp_server.url, mcp_server.token_ref, secrets_resolver, {"get_reference_rate": h}, egress=LOOPBACK)
    with pytest.raises(UpstreamError) as exc:
        await a.read(ctx_for(TENANT_A), call(arguments={**ARGS, "rate_date": "1999-01-01"}))
    assert exc.value.code == "TOOL_ERROR"
    tiny = McpReadAdapter(mcp_server.url, mcp_server.token_ref, secrets_resolver, {"get_reference_rate": h},
                          egress=LOOPBACK, max_result_bytes=10)
    with pytest.raises(Rejected, match="large"):
        await tiny.read(ctx_for(TENANT_A), call())


async def test_wrong_token_is_refused_and_not_echoed(mcp_server: McpServer, secret_dir: Path, secrets_resolver: FileSecretResolver) -> None:
    wrong = write_secret(secret_dir, "wrong-mcp-token", "wrong-" + uuid.uuid4().hex)
    a = McpReadAdapter(mcp_server.url, "wrong-mcp-token", secrets_resolver, {"get_reference_rate": "0" * 64}, egress=LOOPBACK)
    with pytest.raises(UpstreamError) as exc:
        await a.read(ctx_for(TENANT_A), call())
    assert wrong not in str(exc.value)


async def test_private_destination_is_denied_by_default(mcp_server: McpServer, secrets_resolver: FileSecretResolver) -> None:
    a = McpReadAdapter(mcp_server.url, mcp_server.token_ref, secrets_resolver, {"get_reference_rate": "0" * 64},
                       egress=EgressPolicy(allow_plain_http=True))
    with pytest.raises((Rejected, UpstreamError)) as exc:
        await a.read(ctx_for(TENANT_A), call())
    assert "drift" not in str(exc.value)  # it never connected, so it never listed the tool


def test_construction_is_strict(secrets_resolver: FileSecretResolver) -> None:
    with pytest.raises(ValueError):
        McpReadAdapter("http://x.test/mcp", "mcp-token", secrets_resolver, {"t": "h"})  # plain http not allowed
    with pytest.raises(ValueError):
        McpReadAdapter("https://x.test/mcp", "mcp-token", secrets_resolver, {})  # empty allowlist
