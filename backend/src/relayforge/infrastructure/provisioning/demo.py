"""Demo workspace steps that run through the supported application commands (never raw SQL).

The integration engineer registers the synthetic SQL connector (API-011) and requests its validation (API-013)
through `ConnectorStore`, exactly as the API does, with fixed idempotency keys so a rerun replays the stored
responses. The validation itself runs later in the worker. The READ capability registration stays the
CI-only command, and contract drafts need versions that no approved command writes for the demo profile.
"""

from collections.abc import Mapping
from uuid import UUID

from relayforge.application.provisioning.ci_fixture import sql_manifest
from relayforge.application.provisioning.errors import ProvisioningRefused
from relayforge.infrastructure.db.connector_store import ConnectorStore
from relayforge.infrastructure.db.mutations import Caller, StoreError
from relayforge.infrastructure.db.pool import ConnectionProvider

DEMO_CONNECTOR = "Demo example ledger"


class PgDemoSteps:
    def __init__(self, connect: ConnectionProvider) -> None:
        self._store = ConnectorStore(connect)

    def register_connector(self, tenant_id: UUID, engineer_principal_id: UUID) -> Mapping[str, object]:
        caller = Caller(tenant_id, engineer_principal_id, "provisioning-demo")
        body = {
            "name": DEMO_CONNECTOR, "protocol": "SQL", "config": sql_manifest(),
            "read_secret_ref": {"provider": "file", "ref": "example_pg_reader"},
            "network_scopes": ["example-postgres:5432"],
        }
        try:
            created = self._store.create_connector(caller, f"demo-connector-{tenant_id}", body)
            connector_id = UUID(str(created.body["id"]))
            revision_id = UUID(str(created.body["latest_revision"]["id"]))
            validation = self._store.request_validation(
                caller, connector_id, f"demo-validation-{tenant_id}", revision_id
            )
        except StoreError as refused:
            raise ProvisioningRefused(f"DEMO_{refused.code}", refused.message) from refused
        return {
            "connector_instance": {"status": "REGISTERED", "connector_id": str(connector_id)},
            "connector_revision": {"status": "REGISTERED", "connector_revision_id": str(revision_id)},
            "validation": {
                "status": "REQUESTED", "validation_id": str(validation.body["validation_id"]),
                "replayed": validation.replayed,
            },
        }

