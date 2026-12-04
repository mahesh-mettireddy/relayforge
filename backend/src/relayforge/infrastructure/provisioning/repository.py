"""Provisioning repository. Connects as rf_admin (RELAYFORGE_MIGRATE_DSN), the only role that may write
tenants, principals, memberships and grants.

rf_admin bypasses RLS, so the repository does not rely on it: every row is written inside `tenant_transaction`
with `app.tenant_id` set, and every statement filters by tenant_id. A transaction-scoped advisory lock per
workspace slug serializes concurrent runs, and unique constraints back it up. Every created row
emits an `audit_events` row (and the tenant also a `security_audit_events` row, DATA-T60).
"""

import hashlib
import json
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from relayforge.application.provisioning.ci_fixture import sql_manifest
from relayforge.application.provisioning.errors import ProvisioningRefused
from relayforge.application.provisioning.guard import CI_FIXTURE_ISSUER, CI_FIXTURE_WORKSPACE
from relayforge.application.provisioning.model import (
    PROVISIONER_ISSUER,
    PROVISIONER_SUBJECT,
    Identity,
    MemberPlan,
    MemberResult,
)
from relayforge.application.provisioning.roles import SCOPED_RESOURCE_TABLE
from relayforge.domain.ids import PrincipalId, TenantId
from relayforge.infrastructure.db.tenant_context import tenant_transaction

ConnectionProvider = Callable[[], AbstractContextManager["psycopg.Connection[TupleRow]"]]

# The fixed CI connector, or a disposable one the browser spec registers through the API with a random suffix.
CI_DISPOSABLE_NAME = r"^CI example ledger-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"


class PgProvisioningRepository:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect

    def register_ci_sql_read(self, author: Identity, revision_id: UUID) -> UUID:
        """Bind one fixed READ descriptor to a current, author-owned fixture revision."""
        if author.issuer != CI_FIXTURE_ISSUER:
            raise ProvisioningRefused("CI_SCOPE_REQUIRED", "fixture author must use the synthetic issuer")
        manifest = sql_manifest()
        with self._connect() as conn, conn.transaction():
            workspace = conn.execute(
                "SELECT t.id, p.id FROM tenants t JOIN principals p ON p.tenant_id = t.id"
                " WHERE t.slug = %s AND t.status = 'ACTIVE' AND p.issuer = %s AND p.subject = %s"
                " AND p.kind = 'SERVICE' AND p.status = 'ACTIVE' AND EXISTS ("
                " SELECT 1 FROM security_audit_events e WHERE e.event_type = 'provisioning.workspace_created'"
                " AND e.requested_workspace = t.slug AND e.reason_code = 'ci'"
                " AND e.data->>'workspace_id' = t.id::text)",
                (CI_FIXTURE_WORKSPACE, PROVISIONER_ISSUER, PROVISIONER_SUBJECT),
            ).fetchone()
            if workspace is None:
                raise ProvisioningRefused("CI_WORKSPACE_MISSING", "the workspace was not provisioned by CI")
            tenant_id, provisioner = workspace
            with tenant_transaction(conn, tenant_id):
                connector = conn.execute(
                    "SELECT c.id FROM connector_instances c JOIN connector_revisions r"
                    " ON r.tenant_id = c.tenant_id AND r.connector_id = c.id"
                    " WHERE c.tenant_id = %s AND r.id = %s AND c.protocol = 'SQL'"
                    " AND (c.name = 'CI example ledger' OR c.name ~ %s) FOR UPDATE OF c",
                    (tenant_id, revision_id, CI_DISPOSABLE_NAME),
                ).fetchone()
                if connector is None:
                    raise ProvisioningRefused("CI_CONNECTOR_MISSING", "the synthetic connector was not found")
                current = conn.execute(
                    "SELECT r.id, r.lifecycle_state, r.manifest, r.read_secret_ref, r.write_secret_ref,"
                    " r.network_scopes, p.issuer, p.subject, p.status, EXISTS ("
                    " SELECT 1 FROM memberships m WHERE m.tenant_id = r.tenant_id"
                    " AND m.principal_id = r.created_by"
                    " AND m.role_key = 'integration_engineer' AND m.status = 'ACTIVE')"
                    " FROM connector_revisions r JOIN principals p ON p.tenant_id = r.tenant_id"
                    " AND p.id = r.created_by"
                    " WHERE r.tenant_id = %s AND r.connector_id = %s ORDER BY r.revision_no DESC LIMIT 1",
                    (tenant_id, connector[0]),
                ).fetchone()
                if current != (
                    revision_id,
                    "REGISTERED",
                    manifest,
                    {"provider": "file", "ref": "example_pg_reader"},
                    None,
                    ["example-postgres:5432"],
                    author.issuer,
                    author.subject,
                    "ACTIVE",
                    True,
                ):
                    raise ProvisioningRefused(
                        "CI_REVISION_REFUSED", "the current revision must match the authorized fixture"
                    )
                descriptor = {
                    **manifest["capability"],
                    "input_schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {"business_date": {"type": "string", "format": "date"}},
                        "required": ["business_date"],
                    },
                    "output_schema": {"type": "array", "items": {"type": "object"}},
                }
                digest = hashlib.sha256(
                    json.dumps(descriptor, sort_keys=True, separators=(",", ":")).encode()
                ).digest()
                capability_id = uuid.uuid4()
                inserted = conn.execute(
                    "INSERT INTO capabilities (tenant_id,id,connector_revision_id,"
                    " capability_key,capability_version,"
                    " descriptor,descriptor_hash,effect_class,risk_class,"
                    " idempotency_support,reconcile_support,"
                    " external_fencing,credential_class)"
                    " VALUES (%s,%s,%s,%s,1,%s,%s,'READ','LOW','NONE','NONE','NONE','READ')"
                    " ON CONFLICT (tenant_id,connector_revision_id,capability_key,capability_version)"
                    " DO NOTHING RETURNING id",
                    (tenant_id, capability_id, revision_id, descriptor["key"], Jsonb(descriptor), digest),
                ).fetchone()
                if inserted is None:
                    existing = conn.execute(
                        "SELECT id FROM capabilities WHERE tenant_id = %s AND connector_revision_id = %s"
                        " AND capability_key = %s AND capability_version = 1 AND descriptor_hash = %s"
                        " AND effect_class = 'READ' AND credential_class = 'READ'",
                        (tenant_id, revision_id, descriptor["key"], digest),
                    ).fetchone()
                    if existing is None:
                        raise ProvisioningRefused(
                            "CI_CAPABILITY_CONFLICT", "an incompatible capability already exists"
                        )
                    return UUID(str(existing[0]))
                conn.execute(
                    "INSERT INTO audit_events (tenant_id,id,event_type,actor_kind,"
                    " actor_principal_id,decision,"
                    " rule_ids,data) VALUES"
                    " (%s,%s,'provisioning.ci_read_registered','SYSTEM',%s,'ALLOW',%s,%s)",
                    (
                        tenant_id,
                        uuid.uuid4(),
                        provisioner,
                        ["provisioning:ci"],
                        Jsonb(
                            {"capability_id": str(capability_id), "connector_revision_id": str(revision_id)}
                        ),
                    ),
                )
                return capability_id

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
            if plan.resource_table is not None and row is None:
                raise ProvisioningRefused(
                    "WORKSPACE_NOT_PROVISIONED", "a scoped role never creates a workspace"
                )
            tenant_id: UUID = row[0] if row is not None else uuid.uuid4()
            with tenant_transaction(conn, tenant_id):
                return self._apply(conn, plan, tenant_id, tenant_exists=row is not None)

    # ------------------------------------------------------------------------------------------------------
    def _apply(
        self, conn: "psycopg.Connection[TupleRow]", plan: MemberPlan, tenant_id: UUID, *, tenant_exists: bool
    ) -> MemberResult:
        provisioner = self._provisioner(conn, plan, tenant_id, tenant_exists)
        self._require_resource(conn, plan, tenant_id)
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
            resource_id = plan.resource_id if spec.scoped else None
            # An ordinary grant never expires. Every grant of a scoped role expires, and is reused only while
            # it is unexpired and still matches the same resource.
            expiry = (
                "expires_at > now()" if plan.expires_at is not None else "expires_at IS NULL"
            )
            found = conn.execute(
                "SELECT id FROM grants WHERE tenant_id = %s AND principal_id = %s AND permission = %s"  # noqa: S608
                " AND resource_type = %s AND resource_id IS NOT DISTINCT FROM %s AND status = 'ACTIVE'"
                f" AND {expiry} ORDER BY created_at, id LIMIT 1",
                (tenant_id, principal_id, spec.permission, spec.resource_type, resource_id),
            ).fetchone()
            if found is not None:
                grant_ids.append(found[0])
                continue
            grant_id = uuid.uuid4()
            conn.execute(
                "INSERT INTO grants (tenant_id, id, principal_id, permission, resource_type, resource_id,"
                " status, expires_at, granted_by)"
                " VALUES (%s,%s,%s,%s,%s,%s,'ACTIVE',%s,%s)",
                (
                    tenant_id, grant_id, principal_id, spec.permission, spec.resource_type, resource_id,
                    plan.expires_at, provisioner,
                ),
            )
            grant_ids.append(grant_id)
            created_permissions.append(spec.permission)
        if created_permissions:
            self._audit(conn, plan, tenant_id, provisioner, "provisioning.grants_created",
                        {"principal_id": str(principal_id), "role_key": plan.role_key,
                         "permissions": created_permissions,
                         **({"resource_id": str(plan.resource_id), "expires_at": plan.expires_at.isoformat()}
                            if plan.resource_id and plan.expires_at else {})})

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
            resource_id=plan.resource_id,
            expires_at=plan.expires_at,
        )

    @staticmethod
    def _require_resource(
        conn: "psycopg.Connection[TupleRow]", plan: MemberPlan, tenant_id: UUID
    ) -> None:
        if plan.resource_table is None:
            return
        if plan.resource_table not in SCOPED_RESOURCE_TABLE.values() or plan.resource_id is None:
            raise ProvisioningRefused("RESOURCE_INVALID", "a scoped role needs a known resource")
        found = conn.execute(
            f"SELECT 1 FROM {plan.resource_table} WHERE tenant_id = %s AND id = %s",  # noqa: S608
            (tenant_id, plan.resource_id),
        ).fetchone()
        if found is None:
            raise ProvisioningRefused("RESOURCE_NOT_FOUND", "the named resource is not in this workspace")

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
