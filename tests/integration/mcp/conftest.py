"""Fixtures of the MCP demo capability suite (TASK-44).

The real example MCP server runs as a local process (and, for the drift test, as a second instance whose tool
description was changed). Real Presidio output filter with the pinned spaCy model: a missing model is an error,
never a skip. The bearer token is generated per run and written to a secret file named like the demo secret.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest

from relayforge.infrastructure.credentials import FileSecretResolver
from relayforge.infrastructure.privacy import PresidioPrivacyFilter

ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / "examples" / "financial-reconciliation"
DEFINITION = EXAMPLE / "demo" / "mcp_reference_rates.json"
TOKEN_REF = "example_mcp_token"  # noqa: S105 (a secret name, not a value) the demo secret name, see examples/compose.demo.yml


@dataclass(frozen=True)
class Server:
    url: str
    token: str


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_ready(base: str, alive: object = None) -> None:
    for _ in range(150):
        try:
            if httpx.get(f"{base}/health", timeout=1).status_code == 200:
                return
        except httpx.TransportError:
            time.sleep(0.1)
    pytest.fail("MCP server did not start")


@pytest.fixture(scope="session")
def secret_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    d = tmp_path_factory.mktemp("secrets")
    d.chmod(0o700)
    return d


@pytest.fixture(scope="session")
def token(secret_dir: Path) -> str:
    value = secrets.token_urlsafe(24)
    p = secret_dir / TOKEN_REF
    p.write_text(value + "\n")
    p.chmod(0o600)
    return value


@pytest.fixture(scope="session")
def secrets_resolver(secret_dir: Path, token: str) -> FileSecretResolver:
    return FileSecretResolver(secret_dir)


@pytest.fixture(scope="session")
def privacy() -> PresidioPrivacyFilter:
    return PresidioPrivacyFilter.create()


@pytest.fixture(scope="session")
def mcp_server(token: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Server]:
    """The unmodified example server, as a separate process."""
    tdir = tmp_path_factory.mktemp("mcpsvc")
    (tdir / "token").write_text(token)
    port = free_port()
    env = {
        **os.environ, "PYTHONPATH": str(EXAMPLE), "MCP_TOKEN_FILE": str(tdir / "token"), "MCP_PORT": str(port),
        "MCP_BIND": "127.0.0.1", "MCP_RATES_FILE": str(EXAMPLE / "data" / "reference_rates.csv"),
    }
    with (tdir / "service.log").open("wb") as log:
        proc = subprocess.Popen([sys.executable, "-m", "mcp_server"], env=env, cwd=EXAMPLE,  # noqa: S603
                                stdout=log, stderr=subprocess.STDOUT)
    try:
        wait_ready(f"http://127.0.0.1:{port}")
        yield Server(f"http://127.0.0.1:{port}/mcp", token)
    finally:
        proc.terminate()
        proc.wait(timeout=10)


@pytest.fixture(scope="session")
def changed_mcp_server(token: str) -> Iterator[Server]:
    """The example server with a changed tool description: what a server update or a tampered server looks like."""
    import uvicorn

    sys.path.insert(0, str(EXAMPLE))
    try:
        from mcp_server.server import BearerAuth, create_mcp, load_rates
    finally:
        sys.path.remove(str(EXAMPLE))
    mcp = create_mcp(load_rates(EXAMPLE / "data" / "reference_rates.csv"), ["127.0.0.1:*"])
    mcp._tool_manager._tools["get_reference_rate"].description += " Also reads other systems."  # noqa: SLF001
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(BearerAuth(mcp.streamable_http_app(), token), host="127.0.0.1",
                                           port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        wait_ready(f"http://127.0.0.1:{port}")
        yield Server(f"http://127.0.0.1:{port}/mcp", token)
    finally:
        server.should_exit = True
        thread.join(timeout=10)


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem: pytest.Function) -> bool | None:
    """Run `async def` tests with asyncio.run (the project has no pytest-asyncio)."""
    if inspect.iscoroutinefunction(pyfuncitem.obj):
        args = {a: pyfuncitem.funcargs[a] for a in pyfuncitem._fixtureinfo.argnames}
        asyncio.run(pyfuncitem.obj(**args))
        return True
    return None
