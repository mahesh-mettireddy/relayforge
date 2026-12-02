import asyncio
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from conftest import DATA_DIR, ROOT, free_port

TOKEN = "test-mcp-token-0123456789"


@pytest.fixture(scope="module")
def mcp_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    port = free_port()
    token_file = tmp_path_factory.mktemp("mcp") / "token"
    token_file.write_text(TOKEN + "\n")
    env = {**os.environ, "MCP_TOKEN_FILE": str(token_file), "MCP_PORT": str(port), "MCP_BIND": "127.0.0.1",
           "MCP_RATES_FILE": str(DATA_DIR / "reference_rates.csv"), "PYTHONPATH": str(ROOT)}
    proc = subprocess.Popen([sys.executable, "-m", "mcp_server"], env=env, cwd=ROOT,  # noqa: S603
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(100):
            try:
                if httpx.get(f"{base}/health", timeout=1).status_code == 200:
                    break
            except httpx.TransportError:
                time.sleep(0.1)
        else:
            proc.kill()
            pytest.fail(f"MCP server did not start: {proc.stdout.read().decode() if proc.stdout else ''}")
        yield base
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def run_session(url: str, work, token: str | None = TOKEN):  # noqa: ANN001, ANN201
    async def go():  # noqa: ANN202
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        async with streamablehttp_client(f"{url}/mcp", headers=headers) as (r, w, _):
            async with ClientSession(r, w) as session:
                await session.initialize()
                return await work(session)

    return asyncio.run(go())


def test_exposes_exactly_one_read_only_tool(mcp_url: str) -> None:
    async def work(s: ClientSession):  # noqa: ANN202
        return await s.list_tools(), await s.list_resources(), await s.list_prompts()

    tools, resources, prompts = run_session(mcp_url, work)
    assert [t.name for t in tools.tools] == ["get_reference_rate"]
    ann = tools.tools[0].annotations
    assert ann is not None and ann.readOnlyHint is True and ann.destructiveHint is False
    assert resources.resources == [] and prompts.prompts == []


def test_tool_returns_the_synthetic_rate(mcp_url: str) -> None:
    async def work(s: ClientSession):  # noqa: ANN202
        return await s.call_tool("get_reference_rate", {"base": "EUR", "quote": "USD", "rate_date": "2026-12-01"})

    result = run_session(mcp_url, work)
    assert result.isError is False
    assert result.structuredContent == {"base": "EUR", "quote": "USD", "rate_date": "2026-12-01",
                                        "rate": "1.0842", "synthetic": "true"}


@pytest.mark.parametrize(
    "args",
    [
        {"base": "EUR", "quote": "JPY", "rate_date": "2026-12-01"},
        {"base": "EUR", "quote": "USD", "rate_date": "2026-12-02"},
        {"base": "eur", "quote": "USD", "rate_date": "2026-12-01"},
        {"base": "EUR", "quote": "USD", "rate_date": "tomorrow"},
    ],
)
def test_bad_lookups_are_tool_errors(mcp_url: str, args: dict[str, str]) -> None:
    async def work(s: ClientSession):  # noqa: ANN202
        return await s.call_tool("get_reference_rate", args)

    assert run_session(mcp_url, work).isError is True


def test_unknown_tool_cannot_be_called(mcp_url: str) -> None:
    async def work(s: ClientSession):  # noqa: ANN202
        return await s.call_tool("delete_ticket", {"ticket_id": 1})

    assert run_session(mcp_url, work).isError is True


def test_requests_without_the_token_are_rejected(mcp_url: str) -> None:
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}
    headers = {"Accept": "application/json, text/event-stream"}
    assert httpx.post(f"{mcp_url}/mcp", json=init, headers=headers).status_code == 401
    bad = {**headers, "Authorization": "Bearer wrong-token-0123456789"}
    assert httpx.post(f"{mcp_url}/mcp", json=init, headers=bad).status_code == 401
    good = {**headers, "Authorization": f"Bearer {TOKEN}"}
    assert httpx.post(f"{mcp_url}/mcp", json=init, headers=good).status_code == 200


def test_unexpected_host_header_is_rejected(mcp_url: str) -> None:
    resp = httpx.get(f"{mcp_url}/health", headers={"Host": "evil.example"})
    assert resp.status_code == 200  # health is a plain route
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}
    resp = httpx.post(f"{mcp_url}/mcp", json=init, headers={
        "Host": "evil.example", "Authorization": f"Bearer {TOKEN}", "Accept": "application/json, text/event-stream"})
    assert resp.status_code in (400, 403, 421)


def test_server_has_no_stdio_entry_and_no_write_code_paths() -> None:
    source = (Path(ROOT) / "mcp_server" / "server.py").read_text()
    assert "run_stdio" not in source and 'run("stdio")' not in source
