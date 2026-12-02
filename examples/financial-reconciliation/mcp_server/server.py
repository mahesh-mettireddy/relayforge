"""Example MCP server built on the official MCP Python SDK.

Exposes exactly one tool, `get_reference_rate`, which is read-only: it looks up a synthetic currency
reference rate from a CSV file loaded at start-up. It serves streamable HTTP only (D-A12), never stdio.
When MCP_TOKEN_FILE is set, every request except GET /health must carry `Authorization: Bearer <token>`.
"""
from __future__ import annotations

import csv
import hmac
import os
import re
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
Rates = dict[tuple[str, str, str], Decimal]


def load_rates(path: Path) -> Rates:
    rates: Rates = {}
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            rates[(row["base"], row["quote"], row["rate_date"])] = Decimal(row["rate"])
    if not rates:
        raise ValueError(f"no rates in {path}")
    return rates


class BearerAuth:
    """Rejects HTTP requests without the expected bearer token. /health stays open for container probes."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app, self.token = app, token.encode("utf-8")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] != "/health":
            header = dict(scope["headers"]).get(b"authorization", b"")
            if not (header.startswith(b"Bearer ") and hmac.compare_digest(header[7:], self.token)):
                resp = JSONResponse({"error": "unauthorized"}, status_code=401,
                                    headers={"WWW-Authenticate": "Bearer"})
                await resp(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_mcp(rates: Rates, allowed_hosts: list[str]) -> FastMCP:
    mcp = FastMCP(
        "example-reference-rates",
        instructions="Synthetic reference exchange rates for the RelayForge demo. Read-only.",
        stateless_http=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
            allowed_origins=[],
        ),
    )

    @mcp.tool(
        description="Look up the synthetic reference exchange rate for a currency pair on an ISO date."
        " Read-only.",
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True,
                                    openWorldHint=False),
    )
    def get_reference_rate(base: str, quote: str, rate_date: str) -> dict[str, str]:
        if not (CURRENCY_RE.fullmatch(base) and CURRENCY_RE.fullmatch(quote)):
            raise ValueError("base and quote must be three uppercase letters")
        try:
            date.fromisoformat(rate_date)
        except ValueError as e:
            raise ValueError("rate_date must be an ISO date (YYYY-MM-DD)") from e
        rate = rates.get((base, quote, rate_date))
        if rate is None:
            raise ValueError(f"no reference rate for {base}/{quote} on {rate_date}")
        return {"base": base, "quote": quote, "rate_date": rate_date, "rate": str(rate), "synthetic": "true"}

    @mcp.custom_route("/health", methods=["GET"])
    async def health(_: Request) -> Response:
        return JSONResponse({"status": "ok"})

    return mcp


def create_app(rates: Rates, allowed_hosts: list[str], token: str | None) -> ASGIApp:
    app: ASGIApp = create_mcp(rates, allowed_hosts).streamable_http_app()
    return BearerAuth(app, token) if token else app


def main() -> int:
    env = os.environ
    token_file = env.get("MCP_TOKEN_FILE")
    token = Path(token_file).read_text(encoding="utf-8").strip() if token_file else None
    if token_file and len(token or "") < 16:
        print("MCP token is shorter than 16 characters", file=sys.stderr)
        return 1
    default_hosts = "example-mcp:8000,127.0.0.1:*,localhost:*"
    hosts = [h for h in env.get("MCP_ALLOWED_HOSTS", default_hosts).split(",") if h]
    rates = load_rates(Path(env.get("MCP_RATES_FILE", "/app/data/reference_rates.csv")))
    app = create_app(rates, hosts, token)
    uvicorn.run(app, host=env.get("MCP_BIND", "127.0.0.1"), port=int(env.get("MCP_PORT", "8000")),
                log_level="info", proxy_headers=False, server_header=False)
    return 0
