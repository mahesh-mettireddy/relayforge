"""Audit reads and export requests (API-090..092, DATA-T50, DATA-T53).

A query returns the sanitized audit fields (the writers keep `data` to counts, rule IDs, hashes and
references) and writes its own `audit.queried` row. An export request is recorded as an `audit_exports`
row in state REQUESTED. No worker job produces the export file yet: the outbox has no kind for it and
`rf_worker` cannot discover the requests of a tenant. The row therefore stays REQUESTED, and reads as EXPIRED
once `expires_at` passes, so a status never claims progress that did not happen
(docs/interface-requests/api-handlers-g2.md).
"""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from relayforge.infrastructure.db.mutations import (
    Caller,
    Done,
    Mutator,
    Outcome,
    StoreError,
    has_permission,
    write_audit,
)
from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.tenant_context import tenant_transaction

EXPORT_TTL = timedelta(days=7)
FORBIDDEN_KEYS = frozenset({"value", "secret", "password", "token", "api_key"})
EVENT_COLUMNS = (
    "id, occurred_at, run_id, action_id, event_type, actor_kind, actor_principal_id, decision, rule_ids,"
    " reason_code, request_id, trace_id, data, data_ref"
)
EXPORT_COLUMNS = (
    "id, requested_by, filter, state, artifact_id, row_count, expires_at, error_code, created_at,"
    " updated_at, revision"
)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _event(row: tuple[Any, ...]) -> dict[str, Any]:
    data = row[12] if isinstance(row[12], dict) else {}
    return {
        "id": str(row[0]),
        "occurred_at": _iso(row[1]),
        "run_id": str(row[2]) if row[2] else None,
        "action_id": str(row[3]) if row[3] else None,
        "event_type": row[4][:100],
        "actor_kind": row[5],
        "actor_principal_id": str(row[6]) if row[6] else None,
        "decision": row[7],
        "rule_ids": [str(r)[:100] for r in row[8][:100]] if row[8] is not None else None,
        "reason_code": row[9][:100] if row[9] else None,
        "request_id": row[10][:64] if row[10] else None,
        "trace_id": row[11],
        "data": {k: v for k, v in data.items() if k not in FORBIDDEN_KEYS},
        "data_ref": str(row[13]) if row[13] else None,
    }


def _export(row: tuple[Any, ...]) -> dict[str, Any]:
    """The request is stored in `filter` as `{"criteria": {...}, "format": ...}` (no format column)."""
    stored = row[2] if isinstance(row[2], dict) else {}
    state = row[3]
    if state in ("REQUESTED", "RUNNING", "READY") and row[6] <= datetime.now(UTC):
        state = "EXPIRED"  # an export that was not produced in time is expired, never left looking pending
    links: dict[str, Any] = {"self": {"href": f"/v1/audit/exports/{row[0]}"}}
    if state == "READY" and row[4] is not None:
        links["artifact"] = {"href": f"/v1/artifacts/{row[4]}"}
    return {
        "id": str(row[0]),
        "requested_by": str(row[1]),
        "filter": stored.get("criteria", {}),
        "format": stored.get("format"),
        "state": state,
        "artifact_id": str(row[4]) if row[4] else None,
        "row_count": int(row[5]) if row[5] is not None else None,
        "expires_at": _iso(row[6]),
        "error_code": row[7],
        "links": links,
        "created_at": _iso(row[8]),
        "updated_at": _iso(row[9]),
        "revision": int(row[10]),
    }


class AuditStore:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect
        self._mutations = Mutator(connect)

    def list_events(
        self,
        caller: Caller,
        limit: int,
        after: tuple[datetime, UUID] | None,
        *,
        run_id: UUID | None,
        action_id: UUID | None,
        event_type: str | None,
        created_from: datetime | None,
        created_to: datetime | None,
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        tenant = caller.tenant_id
        where = ["tenant_id = %s"]
        params: list[Any] = [tenant]
        for column, value in (("run_id", run_id), ("action_id", action_id), ("event_type", event_type)):
            if value is not None:
                where.append(f"{column} = %s")
                params.append(value)
        if created_from is not None:
            where.append("occurred_at >= %s")
            params.append(created_from)
        if created_to is not None:
            where.append("occurred_at <= %s")
            params.append(created_to)
        if after is not None:
            where.append("(occurred_at, id) < (%s, %s)")
            params.extend(after)
        params.append(limit + 1)
        with self._connect() as conn, tenant_transaction(conn, tenant):
            if not has_permission(conn, tenant, caller.principal_id, "audit:read"):
                raise StoreError("FORBIDDEN", "The caller lacks the required permission.")
            rows = conn.execute(
                f"SELECT {EVENT_COLUMNS} FROM audit_events WHERE {' AND '.join(where)}"  # noqa: S608
                " ORDER BY occurred_at DESC, id DESC LIMIT %s",
                params,
            ).fetchall()
            page = rows[:limit]
            used = sorted(
                name
                for name, value in (
                    ("run_id", run_id),
                    ("action_id", action_id),
                    ("event_type", event_type),
                    ("from", created_from),
                    ("to", created_to),
                    ("cursor", after),
                )
                if value is not None
            )
            write_audit(
                conn,
                caller,
                "audit.queried",
                decision="ALLOW",
                rule_ids=["permission:audit:read"],
                data={"filters": used, "returned": len(page)},
            )
        return [_event(r) for r in page], ((page[-1][1], page[-1][0]) if len(rows) > limit else None)

    def create_export(self, caller: Caller, key: str, body: dict[str, Any]) -> Outcome:
        flt = body["filter"]

        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            start, end = datetime.fromisoformat(flt["from"]), datetime.fromisoformat(flt["to"])
            if start.tzinfo is None or end.tzinfo is None:
                raise _invalid("filter", "TIMEZONE_REQUIRED", "Both times need a UTC offset.")
            if start >= end:
                raise _invalid("filter", "EMPTY_RANGE", "The start must be before the end.")
            export_id = uuid4()
            conn.execute(
                "INSERT INTO audit_exports (tenant_id, id, requested_by, filter, state, expires_at)"
                " VALUES (%s, %s, %s, %s, 'REQUESTED', %s)",
                (
                    caller.tenant_id,
                    export_id,
                    caller.principal_id,
                    Jsonb({"criteria": flt, "format": body["format"]}),
                    datetime.now(UTC) + EXPORT_TTL,
                ),
            )
            row = conn.execute(
                f"SELECT {EXPORT_COLUMNS} FROM audit_exports WHERE tenant_id = %s AND id = %s",  # noqa: S608
                (caller.tenant_id, export_id),
            ).fetchone()
            assert row is not None  # noqa: S101
            return Done(
                202,
                _export(row),
                "audit_export",
                export_id,
                {"format": body["format"], "filter": sorted(flt), "from": flt["from"], "to": flt["to"]},
            )

        return self._mutations.run(
            caller,
            permission="audit:export",
            event="audit.export_requested",
            operation="POST /v1/audit/exports",
            key=key,
            request=body,
            work=work,
        )

    def get_export(self, caller: Caller, export_id: UUID) -> dict[str, Any]:
        tenant = caller.tenant_id
        with self._connect() as conn, tenant_transaction(conn, tenant):
            if not has_permission(conn, tenant, caller.principal_id, "audit:export"):
                raise StoreError("FORBIDDEN", "The caller lacks the required permission.")
            row = conn.execute(
                f"SELECT {EXPORT_COLUMNS} FROM audit_exports WHERE tenant_id = %s AND id = %s",  # noqa: S608
                (tenant, export_id),
            ).fetchone()
        if row is None:
            raise StoreError("NOT_FOUND", "The export was not found.")
        return _export(row)


def _invalid(field: str, code: str, message: str) -> StoreError:
    return StoreError(
        "VALIDATION_FAILED",
        "The export request is not valid.",
        field_errors=[{"field": field, "code": code, "message": message}],
    )
