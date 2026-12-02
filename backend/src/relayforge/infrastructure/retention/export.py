"""Tenant-scoped audit export job (DATA-T53, API `POST /v1/audit/exports`, SEC-42).

Runs as rf_worker, never as rf_admin. Every read happens in a tenant transaction, so row level security limits
the export to one tenant even if a predicate were wrong. The result is an immutable artifact (kind EXPORT,
NDJSON) created in the same transaction that marks the export READY, so a crash leaves either nothing or a
complete export. A RUNNING export left by a crash is picked up again, and a READY export is returned
unchanged.
NDJSON is not a spreadsheet format, so SEC-85 formula neutralisation applies to a future CSV writer, not here.
"""

import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

import psycopg
from psycopg.rows import TupleRow, dict_row
from psycopg.types.json import Jsonb

from relayforge.infrastructure.db.tenant_context import RevisionConflict, compare_and_set, tenant_transaction
from relayforge.infrastructure.retention.plan import RetentionError

log = logging.getLogger(__name__)

MAX_EXPORT_ROWS = 100_000
FILTER_KEYS = frozenset({"from", "to", "event_type", "run_id"})
_NS = uuid5(NAMESPACE_URL, "https://relayforge.invalid/audit-export")
_COLUMNS = (
    "id, occurred_at, run_id, action_id, event_type, actor_kind, actor_principal_id, decision, rule_ids, "
    "reason_code, request_id, trace_id, data, data_ref"
)


@dataclass(frozen=True)
class ExportOutcome:
    export_id: UUID
    state: str
    row_count: int | None
    artifact_id: UUID | None
    error_code: str | None = None


def artifact_id_for(export_id: UUID) -> UUID:
    return uuid5(_NS, f"artifact:{export_id}")


def _parse_filter(raw: dict[str, Any]) -> dict[str, Any]:
    unknown = set(raw) - FILTER_KEYS
    if unknown:
        raise RetentionError("INVALID_FILTER", "unknown keys")
    out: dict[str, Any] = {}
    try:
        for key in ("from", "to"):
            if key in raw:
                value = datetime.fromisoformat(str(raw[key]))
                if value.tzinfo is None:
                    raise ValueError("time zone required")
                out[key] = value
        if "event_type" in raw:
            if not isinstance(raw["event_type"], str) or not raw["event_type"]:
                raise ValueError("event_type")
            out["event_type"] = raw["event_type"]
        if "run_id" in raw:
            out["run_id"] = UUID(str(raw["run_id"]))
    except ValueError as exc:
        raise RetentionError("INVALID_FILTER", "bad value") from exc
    return out


def _line(row: dict[str, Any]) -> bytes:
    return (json.dumps(row, default=str, sort_keys=True, separators=(",", ":")) + "\n").encode()


class AuditExportRunner:
    """Executes `audit_exports` rows with an rf_worker DSN."""

    def __init__(self, worker_dsn: str, clock: Callable[[], datetime] | None = None) -> None:
        self._dsn = worker_dsn
        self._clock = clock or (lambda: datetime.now(UTC))

    def run(self, tenant_id: UUID, export_id: UUID) -> ExportOutcome:
        with psycopg.connect(self._dsn) as conn:
            started = self._start(conn, tenant_id, export_id)
            if isinstance(started, ExportOutcome):
                return started
            revision, requested_by, raw_filter, expires_at = started
            try:
                return self._build(conn, tenant_id, export_id, revision, requested_by, raw_filter, expires_at)
            except Exception as exc:
                conn.rollback()
                code = exc.code if isinstance(exc, RetentionError) else "EXPORT_UNEXPECTED"
                if not isinstance(exc, RetentionError):
                    log.exception("audit export %s failed", export_id)
                return self._fail(conn, tenant_id, export_id, code)

    def _start(self, conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, export_id: UUID) -> Any:
        with tenant_transaction(conn, tenant_id):
            row = conn.execute(
                """SELECT state, revision, requested_by, filter, expires_at, artifact_id, row_count
                   FROM audit_exports WHERE tenant_id = %s AND id = %s FOR UPDATE""",
                (tenant_id, export_id),
            ).fetchone()
            if row is None:
                raise RetentionError("EXPORT_NOT_FOUND")
            state, revision, requested_by, raw_filter, expires_at, artifact_id, row_count = row
            if state == "READY":
                return ExportOutcome(export_id, "READY", row_count, artifact_id)
            if state == "EXPIRED" or expires_at <= self._clock():
                if state != "EXPIRED":
                    compare_and_set(
                        conn, "audit_exports", tenant_id, export_id, revision, {"state": "EXPIRED"}
                    )
                return ExportOutcome(export_id, "EXPIRED", None, None, "EXPORT_EXPIRED")
            if state != "RUNNING":  # REQUESTED, or FAILED being retried
                revision = compare_and_set(
                    conn,
                    "audit_exports",
                    tenant_id,
                    export_id,
                    revision,
                    {"state": "RUNNING", "error_code": None},
                )
        return revision, requested_by, raw_filter, expires_at

    def _build(
        self,
        conn: "psycopg.Connection[TupleRow]",
        tenant_id: UUID,
        export_id: UUID,
        revision: int,
        requested_by: UUID,
        raw_filter: dict[str, Any],
        expires_at: datetime,
    ) -> ExportOutcome:
        flt = _parse_filter(raw_filter)
        params: dict[str, Any] = {"t": tenant_id, "limit": MAX_EXPORT_ROWS + 1}
        params.update({"from": None, "to": None, "event_type": None, "run_id": None})
        params.update(flt)
        with tenant_transaction(conn, tenant_id):
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    f"SELECT {_COLUMNS} FROM audit_events WHERE tenant_id = %(t)s"  # noqa: S608 constant column list
                    " AND (%(from)s::timestamptz IS NULL OR occurred_at >= %(from)s)"
                    " AND (%(to)s::timestamptz IS NULL OR occurred_at < %(to)s)"
                    " AND (%(event_type)s::text IS NULL OR event_type = %(event_type)s)"
                    " AND (%(run_id)s::uuid IS NULL OR run_id = %(run_id)s)"
                    " ORDER BY occurred_at, id LIMIT %(limit)s",
                    params,
                )
                rows = cur.fetchall()
            if len(rows) > MAX_EXPORT_ROWS:
                raise RetentionError("EXPORT_TOO_LARGE")
            body = b"".join(_line(r) for r in rows)
            artifact_id = artifact_id_for(export_id)
            conn.execute(
                """INSERT INTO artifacts (tenant_id, id, kind, content_type, byte_size, checksum_sha256,
                sensitivity,
                          storage_ref, retention_class, expires_at, state, created_by)
                   VALUES (%s, %s, 'EXPORT', 'application/x-ndjson', %s, %s, 'CONFIDENTIAL', %s,
                           'ret:operational', %s, 'ACTIVE', %s) ON CONFLICT (tenant_id, id) DO NOTHING""",
                (
                    tenant_id,
                    artifact_id,
                    len(body),
                    hashlib.sha256(body).digest(),
                    f"pg:{artifact_id}",
                    expires_at,
                    requested_by,
                ),
            )
            conn.execute(
                "INSERT INTO artifact_blobs (tenant_id, artifact_id, content) VALUES (%s, %s, %s) "
                "ON CONFLICT (tenant_id, artifact_id) DO NOTHING",
                (tenant_id, artifact_id, body),
            )
            conn.execute(
                """INSERT INTO tenant_storage_usage (tenant_id, bytes_used, artifact_count)
                   VALUES (%s, %s, 1) ON CONFLICT (tenant_id) DO UPDATE
                   SET bytes_used = tenant_storage_usage.bytes_used + EXCLUDED.bytes_used,
                       artifact_count = tenant_storage_usage.artifact_count + 1, updated_at = now()""",
                (tenant_id, len(body)),
            )
            try:
                compare_and_set(
                    conn,
                    "audit_exports",
                    tenant_id,
                    export_id,
                    revision,
                    {
                        "state": "READY",
                        "artifact_id": artifact_id,
                        "row_count": len(rows),
                        "error_code": None,
                    },
                )
            except RevisionConflict as exc:
                raise RetentionError("EXPORT_CONFLICT") from exc
            conn.execute(
                """INSERT INTO audit_events (tenant_id, id, event_type, actor_kind, decision, data)
                   VALUES (%s, %s, 'audit.export.ready', 'SYSTEM', 'N_A', %s) ON CONFLICT (tenant_id, id)
                   DO NOTHING""",
                (
                    tenant_id,
                    uuid5(_NS, f"audit:{export_id}:ready"),
                    Jsonb({"export_id": str(export_id), "row_count": len(rows), "byte_size": len(body)}),
                ),
            )
        return ExportOutcome(export_id, "READY", len(rows), artifact_id)

    def _fail(
        self, conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, export_id: UUID, code: str
    ) -> ExportOutcome:
        with tenant_transaction(conn, tenant_id):
            row = conn.execute(
                "SELECT revision FROM audit_exports WHERE tenant_id = %s AND id = %s FOR UPDATE",
                (tenant_id, export_id),
            ).fetchone()
            if row is not None:
                compare_and_set(
                    conn,
                    "audit_exports",
                    tenant_id,
                    export_id,
                    row[0],
                    {"state": "FAILED", "error_code": code},
                )
            conn.execute(
                """INSERT INTO audit_events (tenant_id, id, event_type, actor_kind, decision,
                reason_code, data)
                   VALUES (%s, %s, 'audit.export.failed', 'SYSTEM', 'N_A', %s, %s) ON CONFLICT
                   (tenant_id, id) DO NOTHING""",
                (
                    tenant_id,
                    uuid5(_NS, f"audit:{export_id}:failed:{code}:{row[0] if row else 0}"),
                    code,
                    Jsonb({"export_id": str(export_id)}),
                ),
            )
        return ExportOutcome(export_id, "FAILED", None, None, code)
