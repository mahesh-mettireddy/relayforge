"""Provisioning repository. Connects as rf_admin (RELAYFORGE_MIGRATE_DSN), the only role that may write
tenants, principals, memberships and grants.

rf_admin bypasses RLS, so the repository does not rely on it: every row is written inside `tenant_transaction`
with `app.tenant_id` set, and every statement filters by tenant_id. A transaction-scoped advisory lock per
workspace slug serializes concurrent runs, and unique constraints back it up. Every created row
emits an `audit_events` row (and the tenant also a `security_audit_events` row, DATA-T60).
"""
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from relayforge.application.provisioning.errors import ProvisioningRefused
from relayforge.application.provisioning.model import (
    PROVISIONER_ISSUER,
    PROVISIONER_SUBJECT,
    MemberPlan,
    MemberResult,
)
from relayforge.domain.ids import PrincipalId, TenantId
from relayforge.infrastructure.db.tenant_context import tenant_transaction

ConnectionProvider = Callable[[], AbstractContextManager["psycopg.Connection[TupleRow]"]]


class PgProvisioningRepository:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect

    def ensure_member(self, plan: MemberPlan) -> MemberResult:
        with self._connect() as conn, conn.transaction():
            conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"relayforge.provisioning:{plan.workspace_slug}",),
            )
            row = conn.execute(
                "SELECT id, status FROM tenants WHERE slug = %s", (plan.workspace_slug,)
            ).fetchone()
            if row is not None and row[1] != "ACTIVE":
                raise ProvisioningRefused("WORKSPACE_NOT_ACTIVE", "the workspace exists but is not ACTIVE")
            tenant_id: UUID = row[0] if row is not None else uuid.uuid4()
            with tenant_transaction(conn, tenant_id):
                return self._apply(conn, plan, tenant_id, tenant_exists=row is not None)

    # ------------------------------------------------------------------------------------------------------
    def _apply(
        self, conn: "psycopg.Connection[TupleRow]", plan: MemberPlan, tenant_id: UUID, *, tenant_exists: bool
    ) -> MemberResult:
        provisioner = self._provisioner(conn, plan, tenant_id, tenant_exists)
        ident = plan.identity
        existing = conn.execute(
            "SELECT id, status FROM principals WHERE tenant_id = %s AND issuer = %s AND subject = %s",
            (tenant_id, ident.issuer, ident.subject),
        ).fetchone()
        if existing is not None and existing[1] != "ACTIVE":
            raise ProvisioningRefused("PRINCIPAL_REVOKED", "the principal is revoked and is not re-enabled")
        principal_created = existing is None
        principal_id: UUID = existing[0] if existing is not None else uuid.uuid4()
        if principal_created:
            conn.execute(
                "INSERT INTO principals (tenant_id, id, issuer, subject, kind, display_name, status)"
                " VALUES (%s,%s,%s,%s,'HUMAN',%s,'ACTIVE')",
                (tenant_id, principal_id, ident.issuer, ident.subject, ident.email),
            )
            self._audit(conn, plan, tenant_id, provisioner, "provisioning.principal_created",
                        {"principal_id": str(principal_id), "kind": "HUMAN"})

        if plan.separated_from:
            clash = conn.execute(
                "SELECT role_key FROM memberships WHERE tenant_id = %s AND principal_id = %s"
                " AND status = 'ACTIVE' AND role_key = ANY(%s) LIMIT 1",
                (tenant_id, principal_id, sorted(plan.separated_from)),
            ).fetchone()
            if clash is not None:
                raise ProvisioningRefused(
                    "SEPARATION_OF_DUTIES", "the principal already holds a role that must stay separate"
                )

        member = conn.execute(
            "SELECT id FROM memberships WHERE tenant_id = %s AND principal_id = %s AND role_key = %s"
            " AND status = 'ACTIVE'",
            (tenant_id, principal_id, plan.role_key),
        ).fetchone()
        membership_created = member is None
        membership_id: UUID = member[0] if member is not None else uuid.uuid4()
        if membership_created:
            conn.execute(
                "INSERT INTO memberships (tenant_id, id, principal_id, role_key, status, granted_by)"
                " VALUES (%s,%s,%s,%s,'ACTIVE',%s)",
                (tenant_id, membership_id, principal_id, plan.role_key, provisioner),
            )
            self._audit(conn, plan, tenant_id, provisioner, "provisioning.membership_created",
                        {"principal_id": str(principal_id), "membership_id": str(membership_id),
                         "role_key": plan.role_key})

        grant_ids: list[UUID] = []
        created_permissions: list[str] = []
        for spec in plan.grants:
            found = conn.execute(
                "SELECT id FROM grants WHERE tenant_id = %s AND principal_id = %s AND permission = %s"
                " AND resource_type = %s AND resource_id IS NULL AND status = 'ACTIVE' AND expires_at IS NULL"
                " ORDER BY created_at, id LIMIT 1",
                (tenant_id, principal_id, spec.permission, spec.resource_type),
            ).fetchone()
            if found is not None:
                grant_ids.append(found[0])
                continue
            grant_id = uuid.uuid4()
            conn.execute(
                "INSERT INTO grants (tenant_id, id, principal_id, permission, resource_type, status,"
                " granted_by)"
                " VALUES (%s,%s,%s,%s,%s,'ACTIVE',%s)",
                (tenant_id, grant_id, principal_id, spec.permission, spec.resource_type, provisioner),
            )
            grant_ids.append(grant_id)
            created_permissions.append(spec.permission)
        if created_permissions:
            self._audit(conn, plan, tenant_id, provisioner, "provisioning.grants_created",
                        {"principal_id": str(principal_id), "role_key": plan.role_key,
                         "permissions": created_permissions})

        if tenant_exists and (principal_created or membership_created or created_permissions):
            # API_CONTRACTS API-111, API-114: authorization changes bump the revocation epoch.
            conn.execute(
                "UPDATE tenants SET revocation_epoch = revocation_epoch + 1, revision = revision + 1,"
                " updated_at = now() WHERE id = %s",
                (tenant_id,),
            )
        return MemberResult(
            tenant_id=TenantId(tenant_id),
            principal_id=PrincipalId(principal_id),
            membership_id=membership_id,
            grant_ids=tuple(grant_ids),
            role_key=plan.role_key,
            tenant_created=not tenant_exists,
            principal_created=principal_created,
            membership_created=membership_created,
            grants_created=len(created_permissions),
        )

    def _provisioner(
        self, conn: "psycopg.Connection[TupleRow]", plan: MemberPlan, tenant_id: UUID, tenant_exists: bool
    ) -> UUID:
        """The SERVICE principal that is `granted_by` and the audit actor. It has no membership and no grant.
        Its issuer is not an OIDC issuer, so no token can ever resolve to it."""
        if tenant_exists:
            row = conn.execute(
                "SELECT id FROM principals WHERE tenant_id = %s AND issuer = %s AND subject = %s",
                (tenant_id, PROVISIONER_ISSUER, PROVISIONER_SUBJECT),
            ).fetchone()
            if row is None:
                raise ProvisioningRefused(
                    "WORKSPACE_NOT_PROVISIONED", "the workspace was not created by provisioning"
                )
            return row[0]  # type: ignore[no-any-return]
        provisioner = uuid.uuid4()
        conn.execute(
            "INSERT INTO tenants (id, slug, display_name, status) VALUES (%s,%s,%s,'ACTIVE')",
            (tenant_id, plan.workspace_slug, plan.workspace_name),
        )
        conn.execute("INSERT INTO workspace_settings (tenant_id) VALUES (%s)", (tenant_id,))
        conn.execute(
            "INSERT INTO principals (tenant_id, id, issuer, subject, kind, display_name, status)"
            " VALUES (%s,%s,%s,%s,'SERVICE','Provisioning service','ACTIVE')",
            (tenant_id, provisioner, PROVISIONER_ISSUER, PROVISIONER_SUBJECT),
        )
        conn.execute(
            "INSERT INTO security_audit_events (id, event_type, requested_workspace, reason_code, data)"
            " VALUES (%s,'provisioning.workspace_created',%s,%s,%s)",
            (uuid.uuid4(), plan.workspace_slug, plan.profile, Jsonb({"workspace_id": str(tenant_id)})),
        )
        self._audit(conn, plan, tenant_id, provisioner, "provisioning.workspace_created",
                    {"workspace_id": str(tenant_id), "provisioner_id": str(provisioner)})
        return provisioner

    @staticmethod
    def _audit(
        conn: "psycopg.Connection[TupleRow]", plan: MemberPlan, tenant_id: UUID, actor: UUID, event_type: str,
        data: dict[str, Any],
    ) -> None:
        conn.execute(
            "INSERT INTO audit_events (tenant_id, id, event_type, actor_kind, actor_principal_id, decision,"
            " rule_ids, data) VALUES (%s,%s,%s,'SYSTEM',%s,'ALLOW',%s,%s)",
            (tenant_id, uuid.uuid4(), event_type, actor, [f"provisioning:{plan.profile}"], Jsonb(data)),
        )
