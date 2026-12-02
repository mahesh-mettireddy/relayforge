"""Idempotency keys (DATA-T24, API-C idempotency rules).

The key row is written in the same transaction as the business rows, so a committed key is always COMPLETED
and a rolled-back attempt leaves nothing behind. A second request with the same key waits on the unique index
until the first commits, then sees the stored response. The scope is tenant, principal, operation and key.
"""

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

KEY_TTL_HOURS = 24


class IdempotencyKeyReused(Exception):
    """The key was used before with a different request."""


class IdempotencyInProgress(Exception):
    """The key belongs to a request that has not completed."""


@dataclass(frozen=True)
class StoredResponse:
    status: int
    body: dict[str, Any]
    resource_id: UUID | None


def request_hash(operation: str, body: Any) -> bytes:
    """SHA-256 over the operation and the canonical JSON of the validated request."""
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return hashlib.sha256(f"{operation}\n{canonical}".encode()).digest()


def begin(
    conn: "psycopg.Connection[TupleRow]",
    tenant_id: UUID,
    principal_id: UUID,
    operation: str,
    key: str,
    req_hash: bytes,
) -> tuple[UUID | None, StoredResponse | None]:
    """Claim the key. Returns (row id, None) for a new key or (None, stored response) for a replay."""
    row_id = uuid.uuid4()
    inserted = conn.execute(
        "INSERT INTO idempotency_keys (tenant_id, id, principal_id, operation, key, request_hash, state,"
        " expires_at)"
        " VALUES (%s,%s,%s,%s,%s,%s,'IN_PROGRESS', now() + make_interval(hours => %s))"
        " ON CONFLICT (tenant_id, principal_id, operation, key) DO NOTHING RETURNING id",
        (tenant_id, row_id, principal_id, operation, key, req_hash, KEY_TTL_HOURS),
    ).fetchone()
    if inserted is not None:
        return row_id, None
    row = conn.execute(
        "SELECT request_hash, state, response_status, response_body, resource_id FROM idempotency_keys"
        " WHERE tenant_id = %s AND principal_id = %s AND operation = %s AND key = %s",
        (tenant_id, principal_id, operation, key),
    ).fetchone()
    if row is None:  # removed by the retention job between the two statements
        raise IdempotencyInProgress()
    if bytes(row[0]) != req_hash:
        raise IdempotencyKeyReused()
    if row[1] != "COMPLETED" or row[2] is None or row[3] is None:
        raise IdempotencyInProgress()
    return None, StoredResponse(int(row[2]), dict(row[3]), row[4])


def complete(
    conn: "psycopg.Connection[TupleRow]",
    tenant_id: UUID,
    row_id: UUID,
    status: int,
    body: dict[str, Any],
    resource_type: str,
    resource_id: UUID,
) -> None:
    updated = conn.execute(
        "UPDATE idempotency_keys SET state = 'COMPLETED', response_status = %s, response_body = %s,"
        " resource_type = %s, resource_id = %s WHERE tenant_id = %s AND id = %s AND state = 'IN_PROGRESS'",
        (status, Jsonb(body), resource_type, resource_id, tenant_id, row_id),
    ).rowcount
    if updated != 1:
        raise RuntimeError("idempotency row was not in progress")
