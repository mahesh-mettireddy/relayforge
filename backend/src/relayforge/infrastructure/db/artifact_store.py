"""Artifacts: metadata lists and reads (API-048, API-100, API-101, DATA-T40).

An artifact view never carries the storage reference. The blob of an artifact was filtered by the privacy
layer before it was stored (run inputs, evidence, reports), so a read returns what was stored and adds no
filtering of its own. Reads check `artifact:read` (default deny) inside the tenant.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from relayforge.infrastructure.db.mutations import Caller, StoreError, has_permission
from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.tenant_context import tenant_transaction

ARTIFACT_COLUMNS = (
    "a.id, a.kind, a.content_type, a.byte_size, a.checksum_sha256, a.sensitivity, a.retention_class,"
    " a.expires_at, a.legal_hold, a.state, a.created_by, a.source_run_id, a.original_name, a.created_at"
)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def artifact_dict(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": str(row[0]),
        "kind": row[1],
        "content_type": row[2],
        "byte_size": int(row[3]),
        "checksum_sha256": bytes(row[4]).hex(),
        "sensitivity": row[5],
        "retention_class": row[6],
        "expires_at": _iso(row[7]),
        "legal_hold": bool(row[8]),
        "state": row[9],
        "created_by": str(row[10]) if row[10] else None,
        "source_run_id": str(row[11]) if row[11] else None,
        "original_name": row[12],
        "created_at": _iso(row[13]),
    }


class ArtifactStore:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect

    def list_for_run(
        self, caller: Caller, run_id: UUID, limit: int, after: tuple[datetime, UUID] | None
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        """The artifacts a run produced (`source_run_id`) and the input artifact it was admitted with."""
        tenant = caller.tenant_id
        where = [
            "a.tenant_id = %s",
            "(a.source_run_id = %s OR a.id = (SELECT r.input_artifact_id FROM runs r"
            " WHERE r.tenant_id = a.tenant_id AND r.id = %s))",
        ]
        params: list[Any] = [tenant, run_id, run_id]
        if after is not None:
            where.append("(a.created_at, a.id) < (%s, %s)")
            params.extend(after)
        params.append(limit + 1)
        with self._connect() as conn, tenant_transaction(conn, tenant):
            if not has_permission(conn, tenant, caller.principal_id, "artifact:read"):
                raise StoreError("FORBIDDEN", "The caller lacks the required permission.")
            if (
                conn.execute(
                    "SELECT 1 FROM runs WHERE tenant_id = %s AND id = %s", (tenant, run_id)
                ).fetchone()
                is None
            ):
                raise StoreError("NOT_FOUND", "The run was not found.")
            rows = conn.execute(
                f"SELECT {ARTIFACT_COLUMNS} FROM artifacts a WHERE {' AND '.join(where)}"  # noqa: S608
                " ORDER BY a.created_at DESC, a.id DESC LIMIT %s",
                params,
            ).fetchall()
        page = rows[:limit]
        return [artifact_dict(r) for r in page], ((page[-1][13], page[-1][0]) if len(rows) > limit else None)
