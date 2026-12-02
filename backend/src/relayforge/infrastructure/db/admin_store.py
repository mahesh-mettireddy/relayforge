"""Memberships and workspace settings (API-110..112, API-115, API-116, DATA-T03, DATA-T06).

A membership is a role label and a status. It never grants a permission (SEC-11): grants do. Creating or
changing one bumps the tenant revocation epoch (DATA-CAS-03), so a long running read or a dispatch sees the
change at its next check. The same principal may not hold both sides of a separated pair of roles (SEC-27).
Workspace settings are one revisioned row per tenant, changed with `If-Match` (API-C-09).
"""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg import errors as pgerr
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from relayforge.application.provisioning.roles import ROLE_GRANTS, SEPARATED_ROLES
from relayforge.infrastructure.db.artifact_store import MAX_ARTIFACT_BYTES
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

MEMBERSHIP_COLUMNS = (
    "m.id, p.id, p.display_name, p.kind, m.role_key, m.status, m.granted_by, m.revoked_by, m.revoked_at,"
    " m.reason, m.created_at, m.updated_at, m.revision"
)
MEMBERSHIP_FROM = (
    " FROM memberships m JOIN principals p ON p.tenant_id = m.tenant_id AND p.id = m.principal_id"
)
QUOTA_COLUMNS = (
    "max_concurrent_runs",
    "max_runs_per_hour",
    "max_artifact_bytes_each",
    "max_artifact_bytes_total",
)
SETTINGS_COLUMNS = (
    "max_concurrent_runs, max_runs_per_hour, max_artifact_bytes_each, max_artifact_bytes_total,"
    " run_budget_ceilings, retention_days, updated_by, updated_at, revision"
)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _invalid(field: str, code: str, message: str) -> StoreError:
    return StoreError(
        "VALIDATION_FAILED",
        "The request is not valid.",
        field_errors=[{"field": field, "code": code, "message": message}],
    )


def _membership(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": str(row[0]),
        "principal": {"id": str(row[1]), "display_name": row[2], "kind": row[3]},
        "role_key": row[4],
        "status": row[5],
        "granted_by": str(row[6]),
        "revoked_by": str(row[7]) if row[7] else None,
        "revoked_at": _iso(row[8]),
        "reason": row[9],
        "created_at": _iso(row[10]),
        "updated_at": _iso(row[11]),
        "revision": int(row[12]),
    }


def _decimal(value: Any) -> str:
    text = format(Decimal(str(value)), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _settings(row: tuple[Any, ...]) -> dict[str, Any]:
    ceilings = row[4] if isinstance(row[4], dict) else {}
    retention = row[5] if isinstance(row[5], dict) else {}
    return {
        "quotas": {
            name: (int(row[i]) if row[i] is not None else None) for i, name in enumerate(QUOTA_COLUMNS)
        },
        "run_budget_ceilings": {k: _decimal(v) for k, v in sorted(ceilings.items())},
        "retention_days": {k: int(v) for k, v in sorted(retention.items())},
        "updated_by": str(row[6]) if row[6] else None,
        "updated_at": _iso(row[7]),
        "revision": int(row[8]),
    }


def _bump_epoch(conn: "psycopg.Connection[TupleRow]", tenant: UUID) -> None:
    conn.execute(
        "UPDATE tenants SET revocation_epoch = revocation_epoch + 1, updated_at = now() WHERE id = %s",
        (tenant,),
    )


def _separation(conn: Any, tenant: UUID, principal: UUID, role: str, own_id: UUID | None) -> None:
    """SEC-27: a principal is never maker and checker in one workspace."""
    opposed = SEPARATED_ROLES.get(role, frozenset())
    if not opposed:
        return
    clash = conn.execute(
        "SELECT role_key FROM memberships WHERE tenant_id = %s AND principal_id = %s AND status = 'ACTIVE'"
        " AND role_key = ANY(%s) AND id IS DISTINCT FROM %s",
        (tenant, principal, sorted(opposed), own_id),
    ).fetchone()
    if clash is not None:
        raise _invalid("role_key", "SEPARATION_OF_DUTIES", "The principal holds the opposing role already.")


class AdminStore:
    def __init__(self, connect: ConnectionProvider, trusted_issuer: str) -> None:
        self._connect = connect
        self._mutations = Mutator(connect)
        self._issuer = trusted_issuer

    # ---- memberships ------------------------------------------------------------------------------------
    def list_memberships(
        self, caller: Caller, limit: int, after: tuple[datetime, UUID] | None, status: str | None
    ) -> tuple[list[dict[str, Any]], tuple[datetime, UUID] | None]:
        tenant = caller.tenant_id
        where = ["m.tenant_id = %s"]
        params: list[Any] = [tenant]
        if status is not None:
            where.append("m.status = %s")
            params.append(status)
        if after is not None:
            where.append("(m.created_at, m.id) < (%s, %s)")
            params.extend(after)
        params.append(limit + 1)
        with self._connect() as conn, tenant_transaction(conn, tenant):
            if not has_permission(conn, tenant, caller.principal_id, "membership:read"):
                raise StoreError("FORBIDDEN", "The caller lacks the required permission.")
            rows = conn.execute(
                f"SELECT {MEMBERSHIP_COLUMNS}{MEMBERSHIP_FROM} WHERE {' AND '.join(where)}"  # noqa: S608
                " ORDER BY m.created_at DESC, m.id DESC LIMIT %s",
                params,
            ).fetchall()
        page = rows[:limit]
        return [_membership(r) for r in page], ((page[-1][10], page[-1][0]) if len(rows) > limit else None)

    def create_membership(self, caller: Caller, key: str, body: dict[str, Any]) -> Outcome:
        ref, role = body["principal_ref"], body["role_key"]

        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            tenant = caller.tenant_id
            if role not in ROLE_GRANTS:
                raise _invalid("role_key", "ROLE_UNKNOWN", f"The role is one of {sorted(ROLE_GRANTS)}.")
            if ref["issuer"] != self._issuer:
                raise _invalid(
                    "principal_ref.issuer", "ISSUER_NOT_TRUSTED", "The issuer is not the configured one."
                )
            found = conn.execute(
                "SELECT id, status FROM principals WHERE tenant_id = %s AND issuer = %s AND subject = %s",
                (tenant, ref["issuer"], ref["subject"]),
            ).fetchone()
            if found is None:
                principal = uuid4()
                conn.execute(
                    "INSERT INTO principals (tenant_id, id, issuer, subject, kind, status)"
                    " VALUES (%s, %s, %s, %s, 'HUMAN', 'ACTIVE')",
                    (tenant, principal, ref["issuer"], ref["subject"]),
                )
            else:
                principal = found[0]
                if found[1] != "ACTIVE":
                    raise _invalid("principal_ref", "PRINCIPAL_REVOKED", "The principal is revoked.")
            if (
                conn.execute(
                    "SELECT 1 FROM memberships WHERE tenant_id = %s AND principal_id = %s"
                    " AND status = 'ACTIVE'",
                    (tenant, principal),
                ).fetchone()
                is not None
            ):
                raise StoreError("DUPLICATE_NAME", "The principal has an active membership already.")
            _separation(conn, tenant, principal, role, None)
            member_id = uuid4()
            conn.execute(
                "INSERT INTO memberships (tenant_id, id, principal_id, role_key, status, granted_by)"
                " VALUES (%s, %s, %s, %s, 'ACTIVE', %s)",
                (tenant, member_id, principal, role, caller.principal_id),
            )
            _bump_epoch(conn, tenant)
            row = conn.execute(
                f"SELECT {MEMBERSHIP_COLUMNS}{MEMBERSHIP_FROM} WHERE m.tenant_id = %s AND m.id = %s",  # noqa: S608
                (tenant, member_id),
            ).fetchone()
            assert row is not None  # noqa: S101
            return Done(
                201,
                _membership(row),
                "membership",
                member_id,
                {"principal_id": str(principal), "role_key": role, "created_principal": found is None},
            )

        return self._mutations.run(
            caller,
            permission="membership:write",
            event="membership.created",
            operation="POST /v1/memberships",
            key=key,
            request=body,
            work=work,
        )

    def update_membership(
        self, caller: Caller, member_id: UUID, key: str, if_match: int, body: dict[str, Any]
    ) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            tenant = caller.tenant_id
            row = conn.execute(
                "SELECT principal_id, role_key, status, revision FROM memberships"
                " WHERE tenant_id = %s AND id = %s FOR UPDATE",
                (tenant, member_id),
            ).fetchone()
            if row is None:
                raise StoreError("NOT_FOUND", "The membership was not found.")
            if int(row[3]) != if_match:
                raise StoreError(
                    "PRECONDITION_FAILED",
                    "The membership changed. Read it again.",
                    details={"current_revision": int(row[3])},
                )
            if row[2] != "ACTIVE":
                raise _invalid("status", "ALREADY_REVOKED", "A revoked membership cannot change.")
            role = body.get("role_key")
            if role is not None:
                if role not in ROLE_GRANTS:
                    raise _invalid("role_key", "ROLE_UNKNOWN", f"The role is one of {sorted(ROLE_GRANTS)}.")
                _separation(conn, tenant, row[0], role, member_id)
            revoke = body.get("status") == "REVOKED"
            conn.execute(
                "UPDATE memberships SET role_key = COALESCE(%s, role_key), status = %s, reason = %s,"
                " revoked_by = %s, revoked_at = CASE WHEN %s THEN now() END, updated_at = now(),"
                " revision = revision + 1"
                " WHERE tenant_id = %s AND id = %s",
                (
                    role,
                    "REVOKED" if revoke else "ACTIVE",
                    body["reason"],
                    caller.principal_id if revoke else None,
                    revoke,
                    tenant,
                    member_id,
                ),
            )
            if revoke:  # the sessions of the principal end now. Authentication also rechecks the membership.
                conn.execute(
                    "UPDATE sessions SET revoked_at = now() WHERE tenant_id = %s AND principal_id = %s"
                    " AND revoked_at IS NULL",
                    (tenant, row[0]),
                )
            _bump_epoch(conn, tenant)
            fresh = conn.execute(
                f"SELECT {MEMBERSHIP_COLUMNS}{MEMBERSHIP_FROM} WHERE m.tenant_id = %s AND m.id = %s",  # noqa: S608
                (tenant, member_id),
            ).fetchone()
            assert fresh is not None  # noqa: S101
            return Done(
                200,
                _membership(fresh),
                "membership",
                member_id,
                {
                    "principal_id": str(row[0]),
                    "from_role": row[1],
                    "to_role": role or row[1],
                    "revoked": revoke,
                    "reason": body["reason"],
                },
            )

        return self._mutations.run(
            caller,
            permission="membership:write",
            event="membership.updated",
            operation=f"PATCH /v1/memberships/{member_id}",
            key=key,
            request={**body, "if_match": if_match},
            work=work,
            resource_id=member_id,
        )

    # ---- workspace settings -----------------------------------------------------------------------------
    def get_settings(self, caller: Caller) -> dict[str, Any]:
        tenant = caller.tenant_id
        with self._connect() as conn, tenant_transaction(conn, tenant):
            if not has_permission(conn, tenant, caller.principal_id, "workspace:read"):
                raise StoreError("FORBIDDEN", "The caller lacks the required permission.")
            row = conn.execute(
                f"SELECT {SETTINGS_COLUMNS} FROM workspace_settings WHERE tenant_id = %s",  # noqa: S608
                (tenant,),
            ).fetchone()
        if row is None:
            raise StoreError("NOT_FOUND", "The workspace settings were not initialized.")
        return _settings(row)

    def update_settings(self, caller: Caller, key: str, if_match: int, body: dict[str, Any]) -> Outcome:
        def work(conn: "psycopg.Connection[TupleRow]") -> Done:
            tenant = caller.tenant_id
            if not body:
                raise _invalid("body", "EMPTY", "Name at least one setting to change.")
            row = conn.execute(
                f"SELECT {SETTINGS_COLUMNS} FROM workspace_settings WHERE tenant_id = %s FOR UPDATE",  # noqa: S608
                (tenant,),
            ).fetchone()
            if row is None:
                raise StoreError("NOT_FOUND", "The workspace settings were not initialized.")
            if int(row[8]) != if_match:
                raise StoreError(
                    "PRECONDITION_FAILED",
                    "The settings changed. Read them again.",
                    details={"current_revision": int(row[8])},
                )
            current = _settings(row)
            quotas = {**current["quotas"], **body.get("quotas", {})}
            ceilings = body.get("run_budget_ceilings", current["run_budget_ceilings"])
            retention = body.get("retention_days", current["retention_days"])
            self._check(quotas, ceilings)
            conn.execute(
                "UPDATE workspace_settings SET max_concurrent_runs = %s, max_runs_per_hour = %s,"
                " max_artifact_bytes_each = %s, max_artifact_bytes_total = %s, run_budget_ceilings = %s,"
                " retention_days = %s, updated_by = %s, updated_at = now(), revision = revision + 1"
                " WHERE tenant_id = %s",
                (
                    *(quotas[name] for name in QUOTA_COLUMNS),
                    Jsonb(ceilings),
                    Jsonb(retention),
                    caller.principal_id,
                    tenant,
                ),
            )
            fresh = conn.execute(
                f"SELECT {SETTINGS_COLUMNS} FROM workspace_settings WHERE tenant_id = %s",  # noqa: S608
                (tenant,),
            ).fetchone()
            assert fresh is not None  # noqa: S101
            return Done(
                200,
                _settings(fresh),
                "workspace_settings",
                tenant,
                {
                    "changed": sorted(body),
                    "quota_fields": sorted(body.get("quotas", {})),
                    "from_revision": if_match,
                },
            )

        try:
            return self._mutations.run(
                caller,
                permission="workspace:write",
                event="workspace_settings.updated",
                operation="PATCH /v1/workspace-settings",
                key=key,
                request={**body, "if_match": if_match},
                work=work,
            )
        except pgerr.CheckViolation as exc:
            raise _invalid("quotas", "OUT_OF_RANGE", "A value is outside what the schema allows.") from exc

    @staticmethod
    def _check(quotas: dict[str, Any], ceilings: dict[str, Any]) -> None:
        each, total = quotas["max_artifact_bytes_each"], quotas["max_artifact_bytes_total"]
        if each is not None and each > MAX_ARTIFACT_BYTES:
            raise _invalid(
                "quotas.max_artifact_bytes_each",
                "ABOVE_HARD_CAP",
                f"One artifact is at most {MAX_ARTIFACT_BYTES} bytes.",
            )
        if each is not None and total is not None and each > total:
            raise _invalid(
                "quotas.max_artifact_bytes_each", "ABOVE_TOTAL", "One artifact cannot exceed the total quota."
            )
        for kind, value in ceilings.items():
            try:
                ok = Decimal(str(value)).is_finite() and Decimal(str(value)) >= 0
            except InvalidOperation:
                ok = False
            if not ok:
                raise _invalid(
                    f"run_budget_ceilings.{kind}", "INVALID", "A ceiling is a decimal that is not negative."
                )
