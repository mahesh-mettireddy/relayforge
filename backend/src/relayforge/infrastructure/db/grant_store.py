"""Grants: list, create and revoke (API-113, API-114, API-117, DATA-T04).

A grant is the only source of a permission (default deny). Creating or revoking one bumps the tenant's
revocation epoch, so a long running read or a dispatch sees the change at its next check (DATA-CAS-03).
A caller can only grant a permission it holds itself, so `grant:write` never widens its holder's authority.
"""

import uuid
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import TupleRow

from relayforge.domain.permissions import PERMISSIONS
from relayforge.infrastructure.db.mutations import (
    Caller,
    Done,
    Mutator,
    Outcome,
    StoreError,
    has_permission,
)
from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.tenant_context import tenant_transaction

COLUMNS = (
    "g.id, g.principal_id, g.permission, g.resource_type, g.resource_id, g.status, g.expires_at,"
    " g.granted_by,"
    " g.revoked_at, g.created_at, g.updated_at, g.revision"
)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _grant(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": str(row[0]),
        "principal_id": str(row[1]),
        "permission": row[2],
        "resource_type": row[3],
        "resource_id": str(row[4]) if row[4] else None,
        "status": row[5],
        "expires_at": _iso(row[6]),
        "granted_by": str(row[7]),
        "revoked_at": _iso(row[8]),
        "created_at": _iso(row[9]),
        "updated_at": _iso(row[10]),
        "revision": int(row[11]),
    }


def _invalid(field: str, code: str, message: str) -> StoreError:
    return StoreError(
        "VALIDATION_FAILED",
        "The grant is not valid.",
        field_errors=[{"field": field, "code": code, "message": message}],
    )


class GrantStore:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect
        self._mutations = Mutator(connect)

    def list_grants(
        self, caller: Caller, limit: int, after: tuple[datetime, UUID] | None, principal_id: UUID | None
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        where = ["g.tenant_id = %s"]
        params: list[Any] = [caller.tenant_id]
        if principal_id is not None:
            where.append("g.principal_id = %s")
            params.append(principal_id)
        if after is not None:
            where.append("(g.created_at, g.id) < (%s, %s)")
            params.extend(after)
        params.append(limit + 1)
        with self._connect() as conn, tenant_transaction(conn, caller.tenant_id):
            if not has_permission(conn, caller.tenant_id, caller.principal_id, "grant:read"):
                raise StoreError("FORBIDDEN", "The caller lacks the required permission.")
            rows = conn.execute(
                f"SELECT {COLUMNS} FROM grants g WHERE {' AND '.join(where)}"  # noqa: S608
                " ORDER BY g.created_at DESC, g.id DESC LIMIT %s",
                params,
            ).fetchall()
        page = rows[:limit]
        return [_grant(r) for r in page], ((page[-1][9], page[-1][0]) if len(rows) > limit else None)

    def create_grant(self, caller: Caller, key: str, body: dict[str, Any]) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            tenant = caller.tenant_id
            if body["permission"] not in PERMISSIONS:
                raise _invalid("permission", "UNKNOWN_PERMISSION", "The permission name is not known.")
            if not has_permission(conn, tenant, caller.principal_id, body["permission"]):
                raise _invalid("permission", "NOT_HELD", "A caller can only grant a permission it holds.")
            expires = body.get("expires_at")
            if expires is not None:
                moment = datetime.fromisoformat(expires)
                if moment.tzinfo is None:
                    raise _invalid("expires_at", "TIMEZONE_REQUIRED", "The expiry needs a UTC offset.")
                if moment <= datetime.now(UTC):
                    raise _invalid("expires_at", "IN_THE_PAST", "The expiry must be in the future.")
            target = conn.execute(
                "SELECT status FROM principals WHERE tenant_id = %s AND id = %s",
                (tenant, body["principal_id"]),
            ).fetchone()
            if target is None or target[0] != "ACTIVE":
                raise _invalid(
                    "principal_id", "NOT_FOUND", "No active principal with this ID in the workspace."
                )
            duplicate = conn.execute(
                "SELECT 1 FROM grants WHERE tenant_id = %s AND principal_id = %s AND permission = %s"
                " AND resource_type = %s AND resource_id IS NOT DISTINCT FROM %s AND status = 'ACTIVE'"
                " AND (expires_at IS NULL OR expires_at > now())",
                (
                    tenant,
                    body["principal_id"],
                    body["permission"],
                    body["resource_type"],
                    body.get("resource_id"),
                ),
            ).fetchone()
            if duplicate is not None:
                raise _invalid("permission", "ALREADY_GRANTED", "An active grant with these values exists.")
            grant_id = uuid.uuid4()
            conn.execute(
                "INSERT INTO grants (tenant_id, id, principal_id, permission, resource_type, resource_id,"
                " status, expires_at, granted_by) VALUES (%s,%s,%s,%s,%s,%s,'ACTIVE',%s,%s)",
                (
                    tenant,
                    grant_id,
                    body["principal_id"],
                    body["permission"],
                    body["resource_type"],
                    body.get("resource_id"),
                    expires,
                    caller.principal_id,
                ),
            )
            self._bump_epoch(conn, tenant)
            created = self._load(conn, tenant, grant_id)
            return Done(
                201,
                created,
                "grant",
                grant_id,
                {"principal_id": str(body["principal_id"]), "permission": body["permission"]},
            )

        return self._mutations.run(
            caller,
            permission="grant:write",
            event="grant.created",
            operation="POST /v1/grants",
            key=key,
            request=body,
            work=work,
        )

    def revoke_grant(self, caller: Caller, grant_id: UUID, key: str, if_match: int, reason: str) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            tenant = caller.tenant_id
            row = conn.execute(
                "SELECT status, revision, principal_id, permission FROM grants"
                " WHERE tenant_id = %s AND id = %s FOR UPDATE",
                (tenant, grant_id),
            ).fetchone()
            if row is None:
                raise StoreError("NOT_FOUND", "The grant was not found.")
            if int(row[1]) != if_match:
                raise StoreError(
                    "PRECONDITION_FAILED",
                    "The grant changed. Read it again.",
                    details={"current_revision": int(row[1])},
                )
            if row[0] != "ACTIVE":
                raise StoreError("STATE_CONFLICT", "The grant is already revoked.")
            conn.execute(
                "UPDATE grants SET status = 'REVOKED', revoked_at = now(), updated_at = now(),"
                " revision = revision + 1 WHERE tenant_id = %s AND id = %s",
                (tenant, grant_id),
            )
            self._bump_epoch(conn, tenant)
            body = self._load(conn, tenant, grant_id)
            return Done(
                200,
                body,
                "grant",
                grant_id,
                {"principal_id": str(row[2]), "permission": row[3], "reason": reason},
            )

        return self._mutations.run(
            caller,
            permission="grant:write",
            event="grant.revoked",
            operation=f"POST /v1/grants/{grant_id}/revoke",
            key=key,
            request={"reason": reason, "if_match": if_match},
            work=work,
            resource_id=grant_id,
        )

    @staticmethod
    def _bump_epoch(conn: "psycopg.Connection[TupleRow]", tenant: UUID) -> None:
        conn.execute(
            "UPDATE tenants SET revocation_epoch = revocation_epoch + 1, updated_at = now() WHERE id = %s",
            (tenant,),
        )

    @staticmethod
    def _load(conn: "psycopg.Connection[TupleRow]", tenant: UUID, grant_id: UUID) -> dict[str, Any]:
        row = conn.execute(
            f"SELECT {COLUMNS} FROM grants g WHERE g.tenant_id = %s AND g.id = %s",  # noqa: S608
            (tenant, grant_id),
        ).fetchone()
        if row is None:
            raise StoreError("NOT_FOUND", "The grant was not found.")
        return _grant(row)
