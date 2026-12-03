"""Idempotent persistence of the business outputs of a deterministic run (ADR-29).

An output is an artifact whose id is derived from (tenant, run, logical name), so a retried activity or a
restarted worker writes it once: the first write wins and later calls return the stored document. The
document carries its provenance (capability, connector revision, source, content hash of what the adapter
returned). `artifacts.checksum_sha256` is the hash of the stored bytes, and a read verifies it.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Any

_NAMESPACE = uuid.UUID("6f1c2b9e-52d4-4f3e-9a0b-1c7d8e2a4b60")
_SENSITIVITY = {"PUBLIC": 0, "INTERNAL": 1, "CONFIDENTIAL": 2, "RESTRICTED": 3}
_NAMES = {v: k for k, v in _SENSITIVITY.items()}


class ArtifactCorrupt(Exception):
    """The stored bytes do not match the recorded hash."""


@dataclass(frozen=True)
class Stored:
    artifact_id: uuid.UUID
    sha256: str
    byte_size: int
    doc: dict[str, Any]
    created: bool


def artifact_id(tenant: uuid.UUID, run: uuid.UUID, name: str) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, f"{tenant}:{run}:{name}")


def strictest(*classes: str) -> str:
    return _NAMES[max(_SENSITIVITY.get(c.upper(), 3) for c in classes)]


def _canonical(doc: dict[str, Any]) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def put_artifact(
    conn: Any,
    tenant: uuid.UUID,
    run: uuid.UUID,
    principal: uuid.UUID | None,
    name: str,
    kind: str,
    doc: dict[str, Any],
    sensitivity: str,
) -> Stored:
    body = _canonical(doc)
    aid = artifact_id(tenant, run, name)
    inserted = conn.execute(
        "INSERT INTO artifacts (tenant_id, id, kind, content_type, byte_size, checksum_sha256, sensitivity,"
        " storage_ref, retention_class, state, created_by, source_run_id, original_name)"
        " VALUES (%s, %s, %s, 'application/json', %s, %s, %s, %s, 'ret:artifact', 'ACTIVE', %s, %s, %s)"
        " ON CONFLICT (tenant_id, id) DO NOTHING RETURNING id",
        (
            tenant,
            aid,
            kind,
            len(body),
            hashlib.sha256(body).digest(),
            sensitivity,
            f"pg:{aid}",
            principal,
            run,
            f"{name}.json"[:255],
        ),
    ).fetchone()
    if inserted is None:
        existing = get_artifact(conn, tenant, run, name)
        if existing is None:
            raise ArtifactCorrupt("the artifact exists but cannot be read")
        return Stored(existing.artifact_id, existing.sha256, existing.byte_size, existing.doc, False)
    conn.execute(
        "INSERT INTO artifact_blobs (tenant_id, artifact_id, content) VALUES (%s, %s, %s)",
        (tenant, aid, body),
    )
    conn.execute(
        "INSERT INTO tenant_storage_usage (tenant_id, bytes_used, artifact_count) VALUES (%s, %s, 1)"
        " ON CONFLICT (tenant_id) DO UPDATE SET"
        " bytes_used = tenant_storage_usage.bytes_used + EXCLUDED.bytes_used,"
        " artifact_count = tenant_storage_usage.artifact_count + 1, updated_at = now()",
        (tenant, len(body)),
    )
    return Stored(aid, hashlib.sha256(body).hexdigest(), len(body), json.loads(body), True)


def get_artifact(conn: Any, tenant: uuid.UUID, run: uuid.UUID, name: str) -> Stored | None:
    aid = artifact_id(tenant, run, name)
    row = conn.execute(
        "SELECT a.checksum_sha256, b.content FROM artifacts a JOIN artifact_blobs b"
        " ON b.tenant_id = a.tenant_id AND b.artifact_id = a.id"
        " WHERE a.tenant_id = %s AND a.id = %s AND a.state = 'ACTIVE'",
        (tenant, aid),
    ).fetchone()
    if row is None:
        return None
    body = bytes(row[1])
    if hashlib.sha256(body).digest() != bytes(row[0]):
        raise ArtifactCorrupt(f"artifact {name} does not match its recorded hash")
    return Stored(aid, hashlib.sha256(body).hexdigest(), len(body), json.loads(body), False)


__all__ = ["ArtifactCorrupt", "Stored", "artifact_id", "get_artifact", "put_artifact", "strictest"]
