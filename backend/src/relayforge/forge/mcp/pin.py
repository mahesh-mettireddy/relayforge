"""Reads the tool listing of a real MCP server and returns the descriptor hashes to pin.

Used when a connector revision is validated, and by the demo pin script. The listing is read with the same
bearer token, egress check and transport as a normal call. Nothing is called.
"""

from __future__ import annotations

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from relayforge.application.ports.secrets import SecretResolver
from relayforge.forge.mcp.adapter import _http_client, descriptor_hash
from relayforge.forge.netpolicy import EgressPolicy


async def list_descriptor_hashes(
    url: str, token_ref: str, secrets: SecretResolver, *, egress: EgressPolicy, timeout_s: float = 10.0
) -> dict[str, str]:
    token = secrets.resolve(token_ref).reveal()
    async with (
        _http_client(egress, token, timeout_s) as client,
        streamable_http_client(url, http_client=client) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        return {t.name: descriptor_hash(t) for t in (await session.list_tools()).tools}
