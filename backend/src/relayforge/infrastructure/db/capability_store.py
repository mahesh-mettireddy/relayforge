"""READ capability registration for one connector revision (see application/connectors/capabilities.py).

Runs as a role that may write `capabilities` (provisioning connects as rf_admin). Every statement filters by
tenant and runs inside `tenant_transaction`. The revision row is locked first, so the state that was checked
is the state that is written.
"""

import uuid
from collections.abc import Callable
from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import TupleRow
from psycopg.types.json import Jsonb

from relayforge.application.connectors.capabilities import (
    NEW_ROW_STATE,
    CapabilityRefused,
    Descriptor,
    RegisteredCapability,
    RevisionView,
)
from relayforge.infrastructure.db.pool import ConnectionProvider
from relayforge.infrastructure.db.tenant_context import tenant_transaction


class PgCapabilityStore:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._connect = connect

    def register_read(
        self,
        tenant_id: UUID,
        revision_id: UUID,
        actor_principal_id: UUID,
        derive: Callable[[RevisionView], Descriptor],
    ) -> RegisteredCapability:
        with self._connect() as conn, conn.transaction(), tenant_transaction(conn, tenant_id):
            view = self._view(conn, tenant_id, revision_id)
            descriptor = derive(view)
            fresh = uuid.uuid4()
            inserted = None
            if view.lifecycle_state == NEW_ROW_STATE:
                inserted = self._insert(conn, tenant_id, fresh, revision_id, descriptor)
            if inserted is None:
                found = conn.execute(
                    "SELECT id FROM capabilities WHERE tenant_id = %s AND connector_revision_id = %s"
                    " AND capability_key = %s AND capability_version = %s AND descriptor_hash = %s"
                    " AND effect_class = 'READ' AND credential_class = 'READ'",
                    (tenant_id, revision_id, descriptor.key, descriptor.version, descriptor.digest),
                ).fetchone()
                if found is None:
                    raise CapabilityRefused(
                        "CAPABILITY_CONFLICT", "no capability matches this revision, key and descriptor"
                    )
                return RegisteredCapability(UUID(str(found[0])), revision_id, descriptor.key, False)
            conn.execute(
                "INSERT INTO audit_events (tenant_id, id, event_type, actor_kind, actor_principal_id,"
                " decision, rule_ids, data) VALUES (%s,%s,'capability.registered','SYSTEM',%s,'ALLOW',%s,%s)",
                (
                    tenant_id, uuid.uuid4(), actor_principal_id, ["capability:register_read"],
                    Jsonb({
                        "capability_id": str(fresh), "connector_revision_id": str(revision_id),
                        "capability_key": descriptor.key, "descriptor_hash": descriptor.digest.hex(),
                    }),
                ),
            )
            return RegisteredCapability(fresh, revision_id, descriptor.key, True)

    @staticmethod
    def _insert(
        conn: "psycopg.Connection[TupleRow]",
        tenant_id: UUID,
        fresh: UUID,
        revision_id: UUID,
        descriptor: Descriptor,
    ) -> Any:
        return conn.execute(
            "INSERT INTO capabilities (tenant_id, id, connector_revision_id, capability_key,"
            " capability_version, descriptor, descriptor_hash, effect_class, risk_class,"
            " idempotency_support, reconcile_support, external_fencing, credential_class)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,'READ','LOW','NONE','NONE','NONE','READ')"
            " ON CONFLICT (tenant_id, connector_revision_id, capability_key, capability_version)"
            " DO NOTHING RETURNING id",
            (
                tenant_id,
                fresh,
                revision_id,
                descriptor.key,
                descriptor.version,
                Jsonb(descriptor.document),
                descriptor.digest,
            ),
        ).fetchone()

    @staticmethod
    def _view(conn: "psycopg.Connection[TupleRow]", tenant_id: UUID, revision_id: UUID) -> RevisionView:
        row: Any = conn.execute(
            "SELECT r.connector_id, c.protocol, r.lifecycle_state, r.manifest,"
            " NOT EXISTS (SELECT 1 FROM connector_revisions n WHERE n.tenant_id = r.tenant_id"
            "             AND n.connector_id = r.connector_id AND n.revision_no > r.revision_no)"
            " FROM connector_revisions r JOIN connector_instances c"
            " ON c.tenant_id = r.tenant_id AND c.id = r.connector_id"
            " WHERE r.tenant_id = %s AND r.id = %s FOR UPDATE OF r",
            (tenant_id, revision_id),
        ).fetchone()
        if row is None:
            raise CapabilityRefused("REVISION_NOT_FOUND", "the connector revision is not in this workspace")
        manifest = row[3] if isinstance(row[3], dict) else {}
        return RevisionView(revision_id, row[0], str(row[1]), str(row[2]), bool(row[4]), manifest)
