"""Reads for the run event stream (API-S-03, API-S-04, API-S-06, DATA-T49) and the LISTEN wake-up.

Events are read as `rf_api` under the tenant context, so another tenant's run has no rows and reads as absent.
The LISTEN connection is a dedicated non-pooled connection: a pooled connection is reset and shared, so it can
not hold a LISTEN (SPK-06). The notification is only a hint to poll sooner.
"""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import TupleRow

from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.run_store import NOTIFY_CHANNEL
from relayforge.infrastructure.db.tenant_context import tenant_transaction

log = logging.getLogger("relayforge.stream")

PAGE_SIZE = 200


@dataclass(frozen=True)
class RunHead:
    last_event_sequence: int
    retention_floor: int


@dataclass(frozen=True)
class StoredEvent:
    run_id: UUID
    sequence: int
    event_id: UUID
    type: str
    occurred_at: str
    control_revision: int
    step_id: UUID | None
    action_id: UUID | None
    attempt_id: UUID | None
    trace_id: str | None
    data: dict[str, Any]
    data_ref: UUID | None

    def message(self) -> dict[str, Any]:
        """API-S-01. Absent optional fields are omitted. `data_ref` is a scoped reference, never a URL."""
        out: dict[str, Any] = {
            "event_id": str(self.event_id),
            "run_id": str(self.run_id),
            "sequence": self.sequence,
            "type": self.type,
            "occurred_at": self.occurred_at,
            "control_revision": self.control_revision,
        }
        for name in ("step_id", "action_id", "attempt_id"):
            value = getattr(self, name)
            if value is not None:
                out[name] = str(value)
        if self.trace_id is not None:
            out["trace_id"] = self.trace_id
        if self.data_ref is not None:
            out["data_ref"] = {"artifact_id": str(self.data_ref)}
        else:
            out["data"] = self.data
        return out


def run_head(conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, run_id: UUID) -> RunHead | None:
    row = conn.execute(
        "SELECT last_event_sequence, event_retention_floor FROM runs WHERE tenant_id = %s AND id = %s",
        (tenant_id, run_id),
    ).fetchone()
    return RunHead(int(row[0]), int(row[1])) if row is not None else None


def events_after(
    conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, run_id: UUID, cursor: int, limit: int = PAGE_SIZE
) -> list[StoredEvent]:
    rows = conn.execute(
        "SELECT sequence, event_id, type, occurred_at, control_revision, step_id, action_id, attempt_id,"
        " trace_id,"
        " data, data_ref FROM run_events WHERE tenant_id = %s AND run_id = %s AND sequence > %s"
        " ORDER BY sequence LIMIT %s",
        (tenant_id, run_id, cursor, limit),
    ).fetchall()
    return [
        StoredEvent(
            run_id,
            int(r[0]),
            r[1],
            r[2],
            r[3].isoformat(),
            int(r[4]),
            r[5],
            r[6],
            r[7],
            r[8],
            dict(r[9]),
            r[10],
        )
        for r in rows
    ]


@dataclass(frozen=True)
class RunPoll:
    head: RunHead | None
    events: list[StoredEvent]


class StreamReader:
    """Synchronous reads, called from worker threads."""

    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect

    def head(self, tenant_id: UUID, run_id: UUID) -> RunHead | None:
        with self._connect() as conn, tenant_transaction(conn, tenant_id):
            return run_head(conn, tenant_id, run_id)

    def page(self, tenant_id: UUID, run_id: UUID, cursor: int) -> list[StoredEvent]:
        with self._connect() as conn, tenant_transaction(conn, tenant_id):
            return events_after(conn, tenant_id, run_id, cursor)

    def poll(self, wanted: dict[tuple[UUID, UUID], int]) -> dict[tuple[UUID, UUID], RunPoll]:
        """One pooled connection for every watched run. One short transaction per tenant."""
        by_tenant: dict[UUID, list[tuple[UUID, int]]] = {}
        for (tenant_id, run_id), cursor in wanted.items():
            by_tenant.setdefault(tenant_id, []).append((run_id, cursor))
        out: dict[tuple[UUID, UUID], RunPoll] = {}
        with self._connect() as conn:
            for tenant_id, runs in by_tenant.items():
                with tenant_transaction(conn, tenant_id):
                    for run_id, cursor in runs:
                        head = run_head(conn, tenant_id, run_id)
                        fresh = (
                            head is not None
                            and head.last_event_sequence > cursor
                            and head.retention_floor <= cursor
                        )
                        out[(tenant_id, run_id)] = RunPoll(
                            head, events_after(conn, tenant_id, run_id, cursor) if fresh else []
                        )
        return out


class NotifyListener:
    """LISTEN on a dedicated connection. Reconnects with a pause. Never required for correctness."""

    def __init__(self, dsn: str, on_notify: Callable[[], None], retry_seconds: float = 2.0) -> None:
        self._dsn = dsn
        self._on_notify = on_notify
        self._retry = retry_seconds

    async def run(self) -> None:
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(self._dsn, autocommit=True) as conn:
                    await conn.execute(f"LISTEN {NOTIFY_CHANNEL}")
                    async for _ in conn.notifies():
                        self._on_notify()
            except asyncio.CancelledError:
                raise
            except Exception:  # polling continues without the hint
                log.warning("stream listener lost its connection, polling only until it returns")
            await asyncio.sleep(self._retry)
