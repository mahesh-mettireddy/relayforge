"""Connectors, revisions, capabilities and validation requests (API-010..API-017, DATA-T08..T12).

Every method runs in one explicit transaction with the tenant set first (DATA-RLS-03). A revision is immutable
apart from its lifecycle columns (DATA-IMM-01), so reconfiguration inserts a new revision. Only secret
reference names are stored and returned. A validation request writes the PENDING report, moves the revision to
VALIDATING and enqueues one `START_VALIDATION` outbox row in the same transaction. The relay delivers it to
the ValidationWorkflow, which completes the report. The API role cannot read the outbox, so that insert
never uses RETURNING.

Interface note (ADR-27): the `If-Match` of a revision revoke is the revision counter of the owning connector,
because `connector_revisions` has no counter of its own.
"""

import hashlib
import json
import uuid
from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from relayforge.application.connectors.validation import SHADOW_READY_CHECKS
from relayforge.domain.connector import CONNECTOR_TABLE, ConnectorEvent, ConnectorState
from relayforge.domain.errors import StateConflict
from relayforge.infrastructure.db.mutations import (
    Caller,
    Done,
    Mutator,
    Outcome,
    StoreError,
    has_permission,
)
from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.tenant_context import RevisionConflict, compare_and_set, tenant_transaction

MAX_PENDING_VALIDATIONS = 10
MAX_REVISIONS_SHOWN = 200
MAX_CAPABILITIES_SHOWN = 500
CLASSIFICATIONS = ("PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED")

REVISION_COLUMNS = (
    "r.id, r.connector_id, r.revision_no, r.lifecycle_state, r.manifest, r.config_hash, r.manifest_hash,"
    " r.adapter_fingerprint, r.read_secret_ref, r.write_secret_ref, r.network_scopes, r.trust_state,"
    " r.validated_at, r.created_by, r.created_at, r.updated_at, r.revoked_at, r.revoke_reason"
)
CONNECTOR_COLUMNS = (
    "i.id, i.name, i.protocol, i.current_revision_id, i.created_by, i.created_at, i.updated_at, i.revision"
)
CAPABILITY_COLUMNS = (
    "c.id, r.connector_id, c.connector_revision_id, c.capability_key, c.capability_version,"
    " c.descriptor_hash,"
    " c.effect_class, c.risk_class, c.idempotency_support, c.reconcile_support, c.external_fencing,"
    " c.absence_is_authoritative, c.credential_class, c.verification_capability_id, c.verification_guarantee,"
    " c.freshness, c.descriptor, r.lifecycle_state, coalesce(h.health_state, 'unknown'), c.created_at"
)
CAPABILITY_FROM = (
    " FROM capabilities c JOIN connector_revisions r ON r.tenant_id = c.tenant_id"
    " AND r.id = c.connector_revision_id LEFT JOIN connector_health h ON h.tenant_id = c.tenant_id"
    " AND h.connector_revision_id = c.connector_revision_id"
)
HEALTH_COLUMNS = "h.health_state, h.circuit_state, h.last_probe_at, h.detail_code"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _digest(document: Any) -> str:
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return hashlib.sha256(b"relayforge.connector.v1\x00" + canonical.encode()).hexdigest()


def _revision(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": str(row[0]),
        "connector_id": str(row[1]),
        "revision_no": int(row[2]),
        "lifecycle_state": row[3],
        "config": row[4],
        "config_hash": bytes(row[5]).hex(),
        "manifest_hash": bytes(row[6]).hex(),
        "adapter_fingerprint": row[7],
        "read_secret_ref": row[8],
        "write_secret_ref": row[9],
        "network_scopes": row[10],
        "trust_state": row[11],
        "validated_at": _iso(row[12]),
        "created_by": str(row[13]),
        "created_at": _iso(row[14]),
        "updated_at": _iso(row[15]),
        "revoked_at": _iso(row[16]),
        "revoke_reason": row[17],
    }


def _capability(row: tuple[Any, ...]) -> dict[str, Any]:
    descriptor = row[16] if isinstance(row[16], dict) else {}
    classification = str(descriptor.get("data_classification", "")).upper()
    return {
        "id": str(row[0]),
        "connector_id": str(row[1]),
        "connector_revision_id": str(row[2]),
        "capability_key": row[3],
        "capability_version": int(row[4]),
        "descriptor_hash": bytes(row[5]).hex(),
        "effect_class": row[6],
        "risk_class": row[7],
        "idempotency_support": row[8],
        "reconcile_support": row[9],
        "external_fencing": row[10],
        "absence_is_authoritative": row[11],
        "credential_class": row[12],
        "verification_capability_id": str(row[13]) if row[13] else None,
        "verification_guarantee": row[14],
        "freshness": row[15],
        "input_schema": descriptor.get("input_schema") or {},
        "output_schema": descriptor.get("output_schema") or {},
        # An absent or unknown classification is the most restrictive one, never the least.
        "data_classification": classification if classification in CLASSIFICATIONS else "RESTRICTED",
        "validation_state": row[17],
        "health_state": row[18],
        "created_at": _iso(row[19]),
    }


def _report(row: tuple[Any, ...]) -> dict[str, Any]:
    checks = []
    for item in row[4] if isinstance(row[4], list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("check_id") or "unnamed")[:100]
        passed = item.get("passed")
        outcome = item.get("outcome") or ("PASS" if passed else "FAIL")
        detail = str(item.get("detail") or item.get("detail_code") or "")
        checks.append(
            {
                "check_id": name,
                "outcome": outcome,
                "critical": name in SHADOW_READY_CHECKS,
                "detail_code": detail[:100] or None,
            }
        )
    return {
        "id": str(row[0]),
        "subject_type": row[1],
        "subject_id": str(row[2]),
        "outcome": row[3],
        "checks": checks[:200],
        "not_tested": [str(t)[:200] for t in (row[5] if isinstance(row[5], list) else [])][:200],
        "config_hash": bytes(row[6]).hex(),
        "started_at": _iso(row[7]),
        "finished_at": _iso(row[8]),
        "artifact_id": str(row[9]) if row[9] else None,
        "requested_by": str(row[10]),
    }


REPORT_COLUMNS = (
    "v.id, v.subject_type, v.subject_id, v.outcome, v.checks, v.not_tested, v.config_hash, v.started_at,"
    " v.finished_at, v.artifact_id, v.requested_by"
)


class ConnectorStore:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect
        self._mutations = Mutator(connect)

    # ---- reads ------------------------------------------------------------------------------------------
    def list_connectors(
        self,
        caller: Caller,
        limit: int,
        after: tuple[datetime, UUID] | None,
        protocol: str | None,
        lifecycle_state: str | None,
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        where = ["i.tenant_id = %s"]
        params: list[Any] = [caller.tenant_id]
        if protocol is not None:
            where.append("i.protocol = %s")
            params.append(protocol)
        if lifecycle_state is not None:
            where.append(
                "(SELECT l.lifecycle_state FROM connector_revisions l WHERE l.tenant_id = i.tenant_id"
                " AND l.connector_id = i.id ORDER BY l.revision_no DESC LIMIT 1) = %s"
            )
            params.append(lifecycle_state)
        if after is not None:
            where.append("(i.created_at, i.id) < (%s, %s)")
            params.extend(after)
        params.append(limit + 1)
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            self._require(conn, caller, "connector:read")
            rows = conn.execute(
                f"SELECT {CONNECTOR_COLUMNS} FROM connector_instances i WHERE {' AND '.join(where)}"  # noqa: S608
                " ORDER BY i.created_at DESC, i.id DESC LIMIT %s",
                params,
            ).fetchall()
            page = rows[:limit]
            items = [self._connector(conn, caller.tenant_id, r) for r in page]
        return items, ((page[-1][5], page[-1][0]) if len(rows) > limit else None)

    def get_connector(self, caller: Caller, connector_id: UUID) -> dict[str, Any]:
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            self._require(conn, caller, "connector:read", connector_id)
            return self._detail(conn, caller.tenant_id, connector_id)

    def list_capabilities(
        self,
        caller: Caller,
        limit: int,
        after: tuple[datetime, UUID] | None,
        connector_id: UUID | None,
        effect_class: str | None,
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        where = ["c.tenant_id = %s", "r.lifecycle_state <> 'REVOKED'"]
        params: list[Any] = [caller.tenant_id]
        if connector_id is not None:
            where.append("r.connector_id = %s")
            params.append(connector_id)
        if effect_class is not None:
            where.append("c.effect_class = %s")
            params.append(effect_class)
        if after is not None:
            where.append("(c.created_at, c.id) < (%s, %s)")
            params.extend(after)
        params.append(limit + 1)
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            self._require(conn, caller, "capability:read")
            rows = conn.execute(
                f"SELECT {CAPABILITY_COLUMNS}{CAPABILITY_FROM} WHERE {' AND '.join(where)}"  # noqa: S608
                " ORDER BY c.created_at DESC, c.id DESC LIMIT %s",
                params,
            ).fetchall()
        page = rows[:limit]
        return [_capability(r) for r in page], ((page[-1][19], page[-1][0]) if len(rows) > limit else None)

    def get_validation(self, caller: Caller, connector_id: UUID, validation_id: UUID) -> dict[str, Any]:
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            self._require(conn, caller, "connector:read", connector_id)
            row = conn.execute(
                f"SELECT {REPORT_COLUMNS} FROM validation_reports v"  # noqa: S608
                " JOIN connector_revisions r ON r.tenant_id = v.tenant_id AND r.id = v.subject_id"
                " WHERE v.tenant_id = %s AND v.id = %s AND v.subject_type = 'CONNECTOR_REVISION'"
                " AND r.connector_id = %s",
                (caller.tenant_id, validation_id, connector_id),
            ).fetchone()
        if row is None:
            raise StoreError("NOT_FOUND", "The validation was not found.")
        return _report(row)

    # ---- mutations --------------------------------------------------------------------------------------
    def create_connector(self, caller: Caller, key: str, body: dict[str, Any]) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            self._check_protocol(body["protocol"], body)
            connector_id, revision_id = uuid.uuid4(), uuid.uuid4()
            created = conn.execute(
                "INSERT INTO connector_instances (tenant_id, id, name, protocol, created_by)"
                " VALUES (%s,%s,%s,%s,%s) ON CONFLICT (tenant_id, name) DO NOTHING RETURNING id",
                (caller.tenant_id, connector_id, body["name"], body["protocol"], caller.principal_id),
            ).fetchone()
            if created is None:
                raise StoreError("DUPLICATE_NAME", "A connector with this name already exists.")
            self._insert_revision(conn, caller, connector_id, revision_id, 1, body["protocol"], body)
            detail = self._summary(conn, caller.tenant_id, connector_id)
            return Done(
                201,
                detail,
                "connector",
                connector_id,
                {"connector_revision_id": str(revision_id), "revision_no": 1},
            )

        return self._mutations.run(
            caller,
            permission="connector:write",
            event="connector.registered",
            operation="POST /v1/connectors",
            key=key,
            request=body,
            work=work,
        )

    def create_revision(
        self, caller: Caller, connector_id: UUID, key: str, if_match: int, body: dict[str, Any]
    ) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            row = conn.execute(
                "SELECT protocol, revision FROM connector_instances"
                " WHERE tenant_id = %s AND id = %s FOR UPDATE",
                (caller.tenant_id, connector_id),
            ).fetchone()
            if row is None:
                raise StoreError("NOT_FOUND", "The connector was not found.")
            if int(row[1]) != if_match:
                raise StoreError(
                    "PRECONDITION_FAILED",
                    "The connector changed. Read it again.",
                    details={"current_revision": int(row[1])},
                )
            latest = conn.execute(
                "SELECT max(revision_no) FROM connector_revisions WHERE tenant_id = %s AND connector_id = %s",
                (caller.tenant_id, connector_id),
            ).fetchone()
            latest_no = int(latest[0]) if latest and latest[0] is not None else 0
            if body["base_revision_no"] != latest_no:
                raise StoreError(
                    "REVISION_CONFLICT",
                    "The base revision is not the latest revision.",
                    details={"latest_revision_no": latest_no},
                )
            self._check_protocol(row[0], body)
            revision_id = uuid.uuid4()
            self._insert_revision(conn, caller, connector_id, revision_id, latest_no + 1, row[0], body)
            self._bump(conn, caller.tenant_id, connector_id, if_match)
            created = self._revision_by_id(conn, caller.tenant_id, revision_id)
            return Done(
                201,
                created,
                "connector_revision",
                revision_id,
                {"connector_id": str(connector_id), "revision_no": latest_no + 1},
            )

        return self._mutations.run(
            caller,
            permission="connector:write",
            event="connector.revision_created",
            operation=f"POST /v1/connectors/{connector_id}/revisions",
            key=key,
            request={"body": body, "if_match": if_match},
            work=work,
            resource_id=connector_id,
        )

    def request_validation(self, caller: Caller, connector_id: UUID, key: str, revision_id: UUID) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            row = conn.execute(
                "SELECT lifecycle_state, config_hash FROM connector_revisions"
                " WHERE tenant_id = %s AND connector_id = %s AND id = %s FOR UPDATE",
                (caller.tenant_id, connector_id, revision_id),
            ).fetchone()
            if row is None:
                raise StoreError("NOT_FOUND", "The connector revision was not found.")
            try:
                CONNECTOR_TABLE.resolve(ConnectorState(row[0]), ConnectorEvent.VALIDATE_REQUESTED)
            except StateConflict:
                raise StoreError(
                    "STATE_CONFLICT",
                    "The revision cannot be validated in its current state.",
                    details={"state": row[0]},
                ) from None
            pending = conn.execute(
                "SELECT count(*) FROM validation_reports WHERE tenant_id = %s AND outcome = 'PENDING'",
                (caller.tenant_id,),
            ).fetchone()
            if pending is not None and pending[0] >= MAX_PENDING_VALIDATIONS:
                raise StoreError(
                    "QUOTA_EXCEEDED",
                    "Too many validations are running.",
                    details={"quota": "max_pending_validations"},
                )
            report_id = uuid.uuid4()
            workflow_id = f"val:{caller.tenant_id}:{report_id}"
            conn.execute(
                "INSERT INTO validation_reports (tenant_id, id, subject_type, subject_id, config_hash,"
                " workflow_id, requested_by) VALUES (%s,%s,'CONNECTOR_REVISION',%s,%s,%s,%s)",
                (caller.tenant_id, report_id, revision_id, row[1], workflow_id, caller.principal_id),
            )
            conn.execute(
                "UPDATE connector_revisions SET lifecycle_state = 'VALIDATING', updated_at = now()"
                " WHERE tenant_id = %s AND id = %s",
                (caller.tenant_id, revision_id),
            )
            conn.execute(
                "INSERT INTO outbox (tenant_id, id, kind, workflow_id, subject_type, subject_id, ref_id,"
                " payload,"
                " state) VALUES (%s,%s,'START_VALIDATION',%s,'CONNECTOR_REVISION',%s,%s,%s,'PENDING')",
                (caller.tenant_id, uuid.uuid4(), workflow_id, revision_id, report_id, Jsonb({})),
            )
            body = {
                "validation_id": str(report_id),
                "status_link": f"/v1/connectors/{connector_id}/validations/{report_id}",
            }
            return Done(
                202,
                body,
                "validation_report",
                report_id,
                {"connector_id": str(connector_id), "connector_revision_id": str(revision_id)},
            )

        return self._mutations.run(
            caller,
            permission="connector:validate",
            event="connector.validation_requested",
            operation=f"POST /v1/connectors/{connector_id}/validate",
            key=key,
            request={"revision_id": str(revision_id)},
            work=work,
            resource_id=connector_id,
        )

    def revoke_revision(
        self, caller: Caller, connector_id: UUID, revision_id: UUID, key: str, if_match: int, reason: str
    ) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            connector = conn.execute(
                "SELECT revision FROM connector_instances WHERE tenant_id = %s AND id = %s FOR UPDATE",
                (caller.tenant_id, connector_id),
            ).fetchone()
            row = conn.execute(
                "SELECT lifecycle_state FROM connector_revisions"
                " WHERE tenant_id = %s AND connector_id = %s AND id = %s FOR UPDATE",
                (caller.tenant_id, connector_id, revision_id),
            ).fetchone()
            if connector is None or row is None:
                raise StoreError("NOT_FOUND", "The connector revision was not found.")
            if int(connector[0]) != if_match:
                raise StoreError(
                    "PRECONDITION_FAILED",
                    "The connector changed. Read it again.",
                    details={"current_revision": int(connector[0])},
                )
            try:
                CONNECTOR_TABLE.resolve(ConnectorState(row[0]), ConnectorEvent.REVOKED)
            except StateConflict:
                raise StoreError(
                    "STATE_CONFLICT",
                    "The revision cannot be revoked in its current state.",
                    details={"state": row[0]},
                ) from None
            conn.execute(
                "UPDATE connector_revisions SET lifecycle_state = 'REVOKED', revoked_by = %s,"
                " revoked_at = now(),"
                " revoke_reason = %s, updated_at = now() WHERE tenant_id = %s AND id = %s",
                (caller.principal_id, reason, caller.tenant_id, revision_id),
            )
            # STM-V-03: activations that cover a capability of this revision end with it.
            revoked = conn.execute(
                "UPDATE activations SET status = 'REVOKED', revoked_by = %s, revoked_at = now(),"
                " revoke_reason = %s, updated_at = now(), revision = revision + 1"
                " WHERE tenant_id = %s AND status IN ('ACTIVE','STALE') AND id IN ("
                "  SELECT ac.activation_id FROM activation_capabilities ac"
                "  JOIN capabilities c ON c.tenant_id = ac.tenant_id AND c.id = ac.capability_id"
                "  WHERE ac.tenant_id = %s AND c.connector_revision_id = %s)",
                (caller.principal_id, "CONNECTOR_REVOKED", caller.tenant_id, caller.tenant_id, revision_id),
            ).rowcount
            self._bump(conn, caller.tenant_id, connector_id, if_match)
            conn.execute(
                "UPDATE tenants SET revocation_epoch = revocation_epoch + 1, updated_at = now()"
                " WHERE id = %s",
                (caller.tenant_id,),
            )
            body = self._revision_by_id(conn, caller.tenant_id, revision_id)
            return Done(
                200,
                body,
                "connector_revision",
                revision_id,
                {"connector_id": str(connector_id), "revoked_activations": revoked},
            )

        return self._mutations.run(
            caller,
            permission="connector:revoke",
            event="connector.revoked",
            operation=f"POST /v1/connectors/{connector_id}/revisions/{revision_id}/revoke",
            key=key,
            request={"reason": reason, "if_match": if_match},
            work=work,
            resource_id=connector_id,
        )

    # ---- helpers ----------------------------------------------------------------------------------------
    @staticmethod
    def _require(
        conn: "psycopg.Connection[TupleRow]", caller: Caller, permission: str, resource: UUID | None = None
    ) -> None:
        if not has_permission(conn, caller.tenant_id, caller.principal_id, permission, resource):
            raise StoreError("FORBIDDEN", "The caller lacks the required permission.")

    @staticmethod
    def _check_protocol(protocol: str, body: dict[str, Any]) -> None:
        """A BUILTIN connector is the platform's own code: no network scope and no credential (DATA-T08)."""
        if protocol != "BUILTIN":
            return
        errors = []
        if body["network_scopes"]:
            errors.append(
                {"field": "network_scopes", "code": "NOT_ALLOWED", "message": "BUILTIN has no network."}
            )
        if body["read_secret_ref"]["provider"] != "none" or body.get("write_secret_ref"):
            errors.append(
                {"field": "read_secret_ref", "code": "NOT_ALLOWED", "message": "BUILTIN has no credential."}
            )
        if errors:
            raise StoreError(
                "VALIDATION_FAILED", "The BUILTIN connector settings are not valid.", field_errors=errors
            )

    @staticmethod
    def _insert_revision(
        conn: "psycopg.Connection[TupleRow]",
        caller: Caller,
        connector_id: UUID,
        revision_id: UUID,
        number: int,
        protocol: str,
        body: dict[str, Any],
    ) -> None:
        write_ref = body.get("write_secret_ref")
        config_hash = bytes.fromhex(
            _digest(
                {
                    "config": body["config"],
                    "read_secret_ref": body["read_secret_ref"],
                    "write_secret_ref": write_ref,
                    "network_scopes": sorted(body["network_scopes"]),
                }
            )
        )
        conn.execute(
            "INSERT INTO connector_revisions (tenant_id, id, connector_id, revision_no, lifecycle_state,"
            " manifest, manifest_hash, config_hash, adapter_fingerprint, read_secret_ref, write_secret_ref,"
            " network_scopes, trust_state, created_by)"
            " VALUES (%s,%s,%s,%s,'REGISTERED',%s,%s,%s,%s,%s,%s,%s,'UNVERIFIED',%s)",
            (
                caller.tenant_id,
                revision_id,
                connector_id,
                number,
                Jsonb(body["config"]),
                bytes.fromhex(_digest(body["config"])),
                config_hash,
                f"registered:{protocol.lower()}:v1",
                Jsonb(body["read_secret_ref"]),
                Jsonb(write_ref) if write_ref else None,
                Jsonb(sorted(body["network_scopes"])),
                caller.principal_id,
            ),
        )

    @staticmethod
    def _bump(conn: "psycopg.Connection[TupleRow]", tenant: UUID, connector_id: UUID, expected: int) -> None:
        try:
            compare_and_set(conn, "connector_instances", tenant, connector_id, expected, {})
        except RevisionConflict:
            raise StoreError("PRECONDITION_FAILED", "The connector changed. Read it again.") from None

    @staticmethod
    def _revision_by_id(
        conn: "psycopg.Connection[TupleRow]", tenant: UUID, revision_id: UUID
    ) -> dict[str, Any]:
        row = conn.execute(
            f"SELECT {REVISION_COLUMNS} FROM connector_revisions r WHERE r.tenant_id = %s AND r.id = %s",  # noqa: S608
            (tenant, revision_id),
        ).fetchone()
        if row is None:
            raise StoreError("NOT_FOUND", "The connector revision was not found.")
        return _revision(row)

    def _connector(
        self, conn: "psycopg.Connection[TupleRow]", tenant: UUID, row: tuple[Any, ...]
    ) -> dict[str, Any]:
        latest = conn.execute(
            f"SELECT {REVISION_COLUMNS} FROM connector_revisions r"  # noqa: S608
            " WHERE r.tenant_id = %s AND r.connector_id = %s ORDER BY r.revision_no DESC LIMIT 1",
            (tenant, row[0]),
        ).fetchone()
        health = None
        state = None
        if latest is not None:
            state = latest[3]
            found = conn.execute(
                f"SELECT {HEALTH_COLUMNS} FROM connector_health h WHERE h.tenant_id = %s"  # noqa: S608
                " AND h.connector_revision_id = %s",
                (tenant, latest[0]),
            ).fetchone()
            if found is not None:
                health = {
                    "health_state": found[0],
                    "circuit_state": found[1],
                    "last_probe_at": _iso(found[2]),
                    "detail_code": found[3],
                }
            if state == "SHADOW_READY" and self._has_effective_activation(conn, tenant, latest[0]):
                state = "ACTIVE"  # ACTIVE is computed from effective activations, never stored (DATA-T09)
        return {
            "id": str(row[0]),
            "name": row[1],
            "protocol": row[2],
            "current_revision_id": str(row[3]) if row[3] else None,
            "effective_state": state or "DISCONNECTED",
            "latest_revision": _revision(latest) if latest is not None else None,
            "health": health,
            "created_by": str(row[4]),
            "created_at": _iso(row[5]),
            "updated_at": _iso(row[6]),
            "revision": int(row[7]),
        }

    @staticmethod
    def _has_effective_activation(
        conn: "psycopg.Connection[TupleRow]", tenant: UUID, revision_id: UUID
    ) -> bool:
        return (
            conn.execute(
                "SELECT 1 FROM activations a JOIN activation_capabilities ac ON ac.tenant_id = a.tenant_id"
                " AND ac.activation_id = a.id JOIN capabilities c ON c.tenant_id = ac.tenant_id"
                " AND c.id = ac.capability_id WHERE a.tenant_id = %s AND a.status = 'ACTIVE'"
                " AND a.expires_at > now() AND c.connector_revision_id = %s LIMIT 1",
                (tenant, revision_id),
            ).fetchone()
            is not None
        )

    def _summary(
        self, conn: "psycopg.Connection[TupleRow]", tenant: UUID, connector_id: UUID
    ) -> dict[str, Any]:
        row = conn.execute(
            f"SELECT {CONNECTOR_COLUMNS} FROM connector_instances i WHERE i.tenant_id = %s AND i.id = %s",  # noqa: S608
            (tenant, connector_id),
        ).fetchone()
        if row is None:
            raise StoreError("NOT_FOUND", "The connector was not found.")
        return self._connector(conn, tenant, row)

    def _detail(
        self, conn: "psycopg.Connection[TupleRow]", tenant: UUID, connector_id: UUID
    ) -> dict[str, Any]:
        detail = self._summary(conn, tenant, connector_id)
        revisions = conn.execute(
            f"SELECT {REVISION_COLUMNS} FROM connector_revisions r WHERE r.tenant_id = %s"  # noqa: S608
            " AND r.connector_id = %s ORDER BY r.revision_no DESC LIMIT %s",
            (tenant, connector_id, MAX_REVISIONS_SHOWN),
        ).fetchall()
        latest = detail["latest_revision"]
        capabilities = (
            conn.execute(
                f"SELECT {CAPABILITY_COLUMNS}{CAPABILITY_FROM}"  # noqa: S608
                " WHERE c.tenant_id = %s AND c.connector_revision_id = %s"
                " ORDER BY c.capability_key, c.capability_version LIMIT %s",
                (tenant, latest["id"], MAX_CAPABILITIES_SHOWN),
            ).fetchall()
            if latest is not None
            else []
        )
        report = conn.execute(
            f"SELECT {REPORT_COLUMNS} FROM validation_reports v"  # noqa: S608
            " JOIN connector_revisions r ON r.tenant_id = v.tenant_id AND r.id = v.subject_id"
            " WHERE v.tenant_id = %s AND v.subject_type = 'CONNECTOR_REVISION' AND r.connector_id = %s"
            " ORDER BY v.created_at DESC, v.id DESC LIMIT 1",
            (tenant, connector_id),
        ).fetchone()
        return {
            **detail,
            "revisions": [_revision(r) for r in revisions],
            "capabilities": [_capability(c) for c in capabilities],
            "latest_validation": _report(report) if report is not None else None,
        }
