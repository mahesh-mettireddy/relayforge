"""The shared shape of an API mutation on PostgreSQL (API-C-08, API-C-14, API-C-15, DATA-RLS-03).

One explicit transaction with the tenant set first. Inside it: the default-deny permission check, the
idempotency key claim, the work, the stored response, and the audit event. A denied attempt commits a
`<event>.denied` audit row and then raises, so the denial is recorded even though nothing else is written.
A failure anywhere else rolls the whole transaction back, including the key row.
"""

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from relayforge.infrastructure.db import idempotency
from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.tenant_context import tenant_transaction

Conn = "psycopg.Connection[TupleRow]"


class StoreError(Exception):
    """A request failed a business check. `code` is an API_CONTRACTS error code, mapped to HTTP by the API."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        field_errors: Sequence[dict[str, str]] = (),
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        self.field_errors = list(field_errors)


@dataclass(frozen=True)
class Caller:
    tenant_id: UUID
    principal_id: UUID
    request_id: str


@dataclass(frozen=True)
class Outcome:
    status: int
    body: dict[str, Any]
    replayed: bool


@dataclass
class Done:
    """What the work of a mutation produced. `audit` holds ids, counts and hashes, never request content."""

    status: int
    body: dict[str, Any]
    resource_type: str
    resource_id: UUID
    audit: dict[str, Any] = field(default_factory=dict)


def has_permission(
    conn: "psycopg.Connection[TupleRow]",
    tenant_id: UUID,
    principal_id: UUID,
    permission: str,
    resource_id: UUID | None = None,
) -> bool:
    """Default deny: only an ACTIVE, unexpired grant of the exact permission allows (API-C-14)."""
    row = conn.execute(
        "SELECT 1 FROM grants WHERE tenant_id = %s AND principal_id = %s AND permission = %s"
        " AND status = 'ACTIVE' AND (expires_at IS NULL OR expires_at > now())"
        " AND (resource_id IS NULL OR resource_id = %s) LIMIT 1",
        (tenant_id, principal_id, permission, resource_id),
    ).fetchone()
    return row is not None


def write_audit(
    conn: "psycopg.Connection[TupleRow]",
    caller: Caller,
    event_type: str,
    *,
    decision: str,
    rule_ids: list[str],
    data: dict[str, Any],
    reason_code: str | None = None,
    run_id: UUID | None = None,
) -> None:
    kind = conn.execute(
        "SELECT kind FROM principals WHERE tenant_id = %s AND id = %s",
        (caller.tenant_id, caller.principal_id),
    ).fetchone()
    conn.execute(
        "INSERT INTO audit_events (tenant_id, id, run_id, event_type, actor_kind, actor_principal_id,"
        " decision,"
        " rule_ids, reason_code, request_id, data) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            caller.tenant_id,
            uuid.uuid4(),
            run_id,
            event_type,
            kind[0] if kind else "HUMAN",
            caller.principal_id,
            decision,
            rule_ids,
            reason_code,
            caller.request_id,
            Jsonb(data),
        ),
    )


def begin_key(
    conn: "psycopg.Connection[TupleRow]", caller: Caller, operation: str, key: str, req_hash: bytes
) -> tuple[UUID | None, idempotency.StoredResponse | None]:
    try:
        return idempotency.begin(conn, caller.tenant_id, caller.principal_id, operation, key, req_hash)
    except idempotency.IdempotencyKeyReused as exc:
        raise StoreError(
            "IDEMPOTENCY_KEY_REUSED", "The idempotency key was used with a different request."
        ) from exc
    except idempotency.IdempotencyInProgress as exc:
        raise StoreError(
            "IDEMPOTENCY_IN_PROGRESS", "A request with this idempotency key is still in progress."
        ) from exc


class Mutator:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect

    def run(
        self,
        caller: Caller,
        *,
        permission: str,
        event: str,
        operation: str,
        key: str,
        request: Any,
        work: Callable[["psycopg.Connection[TupleRow]"], Done],
        resource_id: UUID | None = None,
    ) -> Outcome:
        tenant = caller.tenant_id
        with self._connect() as conn:
            with tenant_transaction(conn, tenant):
                if not has_permission(conn, tenant, caller.principal_id, permission, resource_id):
                    write_audit(
                        conn,
                        caller,
                        f"{event}.denied",
                        decision="DENY",
                        rule_ids=[f"permission:{permission}"],
                        reason_code="FORBIDDEN",
                        data={"operation": operation},
                    )
                    denied = True
                else:
                    denied = False
                    row_id, replay = begin_key(
                        conn, caller, operation, key, idempotency.request_hash(operation, request)
                    )
                    if replay is not None:
                        return Outcome(replay.status, replay.body, True)
                    assert row_id is not None  # noqa: S101
                    done = work(conn)
                    idempotency.complete(
                        conn, tenant, row_id, done.status, done.body, done.resource_type, done.resource_id
                    )
                    write_audit(
                        conn,
                        caller,
                        event,
                        decision="ALLOW",
                        rule_ids=[f"permission:{permission}"],
                        data={"resource_id": str(done.resource_id), **done.audit},
                    )
                    return Outcome(done.status, done.body, False)
            if denied:
                raise StoreError("FORBIDDEN", "The caller lacks the required permission.")
        raise AssertionError("unreachable")  # pragma: no cover
