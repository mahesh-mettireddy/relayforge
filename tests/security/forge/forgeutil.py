"""Helpers of the Forge security suite. Imported by name, so it cannot collide with another conftest."""

from __future__ import annotations

import secrets
import socket
import uuid
from dataclasses import dataclass
from pathlib import Path

from relayforge.domain.ids import PrincipalId, TenantContext, TenantId

REPO = Path(__file__).resolve().parents[3]
EXAMPLE = REPO / "examples" / "financial-reconciliation"
TENANT_A = TenantId(uuid.uuid4())
TENANT_B = TenantId(uuid.uuid4())


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def ctx_for(tenant: TenantId) -> TenantContext:
    return TenantContext(tenant_id=tenant, principal_id=PrincipalId(uuid.uuid4()), request_id="t21")


def write_secret(secret_dir: Path, ref: str, value: str) -> str:
    p = secret_dir / ref
    p.write_text(value + "\n")
    p.chmod(0o600)
    return value


def new_token() -> str:
    return secrets.token_urlsafe(24)


@dataclass(frozen=True)
class Pg:
    host: str
    port: int
    dbname: str
    reader: str
    admin_dsn: str


@dataclass(frozen=True)
class Tickets:
    base: str
    read_ref: str
    read_token: str
    write_token: str
    ticket_id: int


@dataclass(frozen=True)
class McpServer:
    url: str
    token_ref: str
    token: str
