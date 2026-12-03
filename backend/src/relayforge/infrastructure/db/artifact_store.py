"""Artifacts: metadata lists and reads (API-048, API-100, API-101, DATA-T40).

An artifact view never carries the storage reference. The blob of an artifact was filtered by the privacy
layer before it was stored (run inputs, evidence, reports), so a read returns what was stored and adds no
filtering of its own. Reads check `artifact:read` (default deny) inside the tenant.
"""

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import TupleRow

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

log = logging.getLogger("relayforge.api")
MAX_ARTIFACT_BYTES = 8 * 1024 * 1024  # the hard cap of one artifact (DATA-ART-06). A quota can only lower it.
CONTENT_TYPES = ("text/csv", "text/plain", "application/json", "application/pdf", "application/x-ndjson")
UPLOAD_KINDS = ("INPUT_FILE", "ATTACHMENT")
CLASSES = ("PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED")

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


@dataclass(frozen=True)
class Download:
    content: bytes
    checksum: str
    name: str | None


def _invalid(field: str, code: str, message: str) -> StoreError:
    return StoreError(
        "VALIDATION_FAILED",
        "The artifact is not valid.",
        field_errors=[{"field": field, "code": code, "message": message}],
    )


def check_content(content_type: str, content: bytes) -> None:
    """Allowlisted content only (H§9, DATA-ART-04). Text must be UTF-8 without NUL bytes, JSON must parse
    and a PDF must carry its signature, so unknown binary is refused whatever type the client declares."""
    if content_type == "application/pdf":
        if not content.startswith(b"%PDF-"):
            raise _invalid("file", "CONTENT_MISMATCH", "The content is not a PDF document.")
        return
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        raise _invalid("file", "CONTENT_MISMATCH", "The content is not UTF-8 text.") from None
    if "\x00" in text:
        raise _invalid("file", "CONTENT_MISMATCH", "The content holds binary data.")
    if content_type == "application/json":
        try:
            json.loads(text)
        except ValueError:
            raise _invalid("file", "CONTENT_MISMATCH", "The content is not valid JSON.") from None


class ArtifactStore:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect
        self._mutations = Mutator(connect)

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

    def get(self, caller: Caller, artifact_id: UUID, *, download: bool) -> dict[str, Any] | Download:
        """Metadata, or the bytes of an ACTIVE artifact with an `artifact.downloaded` audit row (API-100)."""
        tenant = caller.tenant_id
        with self._connect() as conn, tenant_transaction(conn, tenant):
            if not has_permission(conn, tenant, caller.principal_id, "artifact:read", artifact_id):
                raise StoreError("FORBIDDEN", "The caller lacks the required permission.")
            row = conn.execute(
                f"SELECT {ARTIFACT_COLUMNS} FROM artifacts a WHERE a.tenant_id = %s AND a.id = %s",  # noqa: S608
                (tenant, artifact_id),
            ).fetchone()
            if row is None:
                raise StoreError("NOT_FOUND", "The artifact was not found.")
            if not download:
                return artifact_dict(row)
            if row[9] != "ACTIVE":
                raise StoreError("NOT_FOUND", "The artifact content is no longer available.")
            if int(row[3]) > MAX_ARTIFACT_BYTES:
                raise StoreError(
                    "PAYLOAD_TOO_LARGE",
                    "The artifact is larger than the download limit.",
                    details={"limit_bytes": MAX_ARTIFACT_BYTES},
                )
            blob = conn.execute(
                "SELECT content FROM artifact_blobs WHERE tenant_id = %s AND artifact_id = %s",
                (tenant, artifact_id),
            ).fetchone()
            if blob is None:
                raise StoreError("NOT_FOUND", "The artifact content is no longer available.")
            content = bytes(blob[0])
            digest = hashlib.sha256(content).digest()
            if digest != bytes(row[4]):  # DATA-ART-03: the stored bytes no longer match their checksum
                log.error("artifact integrity check failed: tenant %s artifact %s", tenant, artifact_id)
                raise StoreError("INTERNAL_ERROR", "The artifact failed its integrity check.")
            write_audit(
                conn,
                caller,
                "artifact.downloaded",
                decision="ALLOW",
                rule_ids=["permission:artifact:read"],
                data={
                    "resource_id": str(artifact_id),
                    "byte_size": len(content),
                    "checksum_sha256": digest.hex(),
                },
                run_id=row[11],
            )
        return Download(content, digest.hex(), row[12])

    def upload(
        self,
        caller: Caller,
        key: str,
        *,
        content: bytes,
        content_type: str,
        kind: str,
        sensitivity: str,
        original_name: str | None,
        client_checksum: str | None,
    ) -> Outcome:
        digest = hashlib.sha256(content).digest()
        request = {
            "sha256": digest.hex(),
            "content_type": content_type,
            "kind": kind,
            "sensitivity": sensitivity,
            "original_name": original_name,
        }

        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            tenant = caller.tenant_id
            if client_checksum is not None and client_checksum.lower() != digest.hex():
                raise _invalid("checksum", "MISMATCH", "The checksum does not match the content.")
            check_content(content_type, content)
            settings = conn.execute(
                "SELECT max_artifact_bytes_each, max_artifact_bytes_total, retention_days"
                " FROM workspace_settings WHERE tenant_id = %s",
                (tenant,),
            ).fetchone()
            # A quota that is not configured denies the upload (DATA-ART-02).
            if settings is None or settings[0] is None or settings[1] is None:
                raise StoreError(
                    "QUOTA_EXCEEDED",
                    "No artifact quota is configured for the workspace, so uploads are denied.",
                    details={"configured": False},
                )
            each = min(int(settings[0]), MAX_ARTIFACT_BYTES)
            if len(content) > each:
                raise StoreError(
                    "PAYLOAD_TOO_LARGE",
                    "The artifact is larger than the per-artifact limit.",
                    details={"limit_bytes": each},
                )
            conn.execute(
                "INSERT INTO tenant_storage_usage (tenant_id) VALUES (%s) ON CONFLICT (tenant_id) DO NOTHING",
                (tenant,),
            )
            charged = conn.execute(
                "UPDATE tenant_storage_usage SET bytes_used = bytes_used + %s,"
                " artifact_count = artifact_count + 1, updated_at = now()"
                " WHERE tenant_id = %s AND bytes_used + %s <= %s",
                (len(content), tenant, len(content), int(settings[1])),
            )
            if charged.rowcount != 1:
                raise StoreError(
                    "QUOTA_EXCEEDED",
                    "The workspace storage quota is used up.",
                    details={"limit_bytes": int(settings[1])},
                )
            days = settings[2].get("artifact") if isinstance(settings[2], dict) else None
            expires = datetime.now(UTC) + timedelta(days=int(days)) if isinstance(days, int) else None
            artifact_id = uuid4()
            conn.execute(
                "INSERT INTO artifacts (tenant_id, id, kind, content_type, byte_size, checksum_sha256,"
                " sensitivity, storage_ref, retention_class, expires_at, state, created_by, original_name)"
                " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'ret:artifact',%s,'ACTIVE',%s,%s)",
                (
                    tenant,
                    artifact_id,
                    kind,
                    content_type,
                    len(content),
                    digest,
                    sensitivity,
                    f"pg:{artifact_id}",
                    expires,
                    caller.principal_id,
                    original_name,
                ),
            )
            conn.execute(
                "INSERT INTO artifact_blobs (tenant_id, artifact_id, content) VALUES (%s, %s, %s)",
                (tenant, artifact_id, content),
            )
            row = conn.execute(
                f"SELECT {ARTIFACT_COLUMNS} FROM artifacts a WHERE a.tenant_id = %s AND a.id = %s",  # noqa: S608
                (tenant, artifact_id),
            ).fetchone()
            assert row is not None  # noqa: S101
            return Done(
                201,
                artifact_dict(row),
                "artifact",
                artifact_id,
                {
                    "kind": kind,
                    "content_type": content_type,
                    "sensitivity": sensitivity,
                    "byte_size": len(content),
                    "checksum_sha256": digest.hex(),
                },
            )

        return self._mutations.run(
            caller,
            permission="artifact:write",
            event="artifact.uploaded",
            operation="POST /v1/artifacts",
            key=key,
            request=request,
            work=work,
        )
