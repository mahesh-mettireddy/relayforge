"""Budget reservations, identity and outbox constraints, approval and proposal guards, backup grants.

Revision ID: 0004_hardening
Revises: 0003_rls_roles_grants

Findings: A-03 (RF-B01), B-01, B-02, B-06, B-07 (RF-B06 and review round A), V2-N01, V2-N02, RF-B09 (recovery_mode).
Grants are written from docs/DATA_MODEL.md section 7 plus the two additions listed there for this revision.
"""
import logging
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0004_hardening"
down_revision = "0003_rls_roles_grants"
branch_labels = None
depends_on = None

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"
log = logging.getLogger("alembic.runtime.migration")

APPROVAL_WORKER_UPDATE = ("status", "reason_code", "consumed_logical_action_id", "consumed_at", "revision", "updated_at")
APPROVAL_WORKER_BEFORE = (
    "status", "reason_code", "revision", "updated_at", "consumed_logical_action_id", "consumed_at", "action_id",
    "run_id", "action_hash", "hash_version", "bound_resources", "dependency_vector", "dependency_vector_hash",
    "revocation_epoch", "review_payload_ref", "maker_principal_id", "scope", "expires_at",
)


def _quote(names) -> str:
    return ", ".join(f'"{n}"' for n in names)


def _backup_grants() -> None:
    op.execute((SQL_DIR / "backup_grants.sql").read_text(encoding="utf-8"))
    exists = op.get_bind().execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = 'rf_backup'")).first()
    if exists is None:
        log.warning("rf_backup does not exist: no backup grants were made. Create the role, then run "
                    "backend/migrations/sql/backup_grants.sql as rf_admin.")


def upgrade() -> None:
    bind = op.get_bind()
    bind.connection.cursor().execute((SQL_DIR / "0004_hardening.sql").read_text(encoding="utf-8"))
    # budget_reservations: the worker keeps the ledger, the API only reads it. Nobody deletes (rf_admin retention only).
    op.execute("GRANT SELECT ON budget_reservations TO rf_api")
    op.execute("GRANT SELECT, INSERT ON budget_reservations TO rf_worker")
    op.execute('GRANT UPDATE ("state", "charged", "unknown_usage", "settled_at", "updated_at") '
               "ON budget_reservations TO rf_worker")
    op.execute("REVOKE ALL ON FUNCTION rf_approval_transition_guard(), rf_approval_decision_guard() FROM PUBLIC")
    # V2-N01: the worker no longer needs to rewrite the bound columns of an approval.
    op.execute("REVOKE UPDATE ON approvals FROM rf_worker")
    op.execute(f"GRANT UPDATE ({_quote(APPROVAL_WORKER_UPDATE)}) ON approvals TO rf_worker")
    _backup_grants()


def downgrade() -> None:
    op.execute("UPDATE retention_jobs SET state = 'FAILED', last_error_code = 'DOWNGRADED_PARTIAL' WHERE state = 'PARTIAL'")
    op.execute("ALTER TABLE retention_jobs DROP CONSTRAINT retention_jobs_state_check")
    op.execute("ALTER TABLE retention_jobs ADD CONSTRAINT retention_jobs_state_check "
               "CHECK (state IN ('SCHEDULED','RUNNING','VERIFIED','FAILED'))")
    op.execute("DROP TABLE recovery_mode_events")
    op.execute("DROP TABLE recovery_mode")
    op.execute("DROP FUNCTION rf_recovery_mode_guard(), rf_recovery_mode_audit(), rf_recovery_events_append_only()")
    op.execute("DROP TRIGGER IF EXISTS action_proposals_freeze ON action_proposals")
    op.execute("DROP TRIGGER IF EXISTS approvals_decision_guard ON approvals")
    op.execute("DROP TRIGGER IF EXISTS approvals_transition_guard ON approvals")
    op.execute("DROP TRIGGER IF EXISTS approvals_restrict ON approvals")
    op.execute("DROP FUNCTION IF EXISTS rf_approval_decision_guard()")
    op.execute("DROP FUNCTION IF EXISTS rf_approval_transition_guard()")
    op.execute("REVOKE UPDATE ON approvals FROM rf_worker")
    op.execute(f"GRANT UPDATE ({_quote(c for c in APPROVAL_WORKER_BEFORE)}) ON approvals TO rf_worker")
    op.execute("ALTER TABLE outbox DROP CONSTRAINT outbox_delivery_note_code, DROP CONSTRAINT outbox_payload_shape, "
               "DROP CONSTRAINT outbox_workflow_id_shape")
    op.execute("DROP POLICY identity_lookup ON principals")
    op.execute("DROP POLICY identity_lookup ON memberships")
    op.execute("DROP POLICY identity_lookup ON tenants")
    op.execute("""
        CREATE POLICY identity_lookup ON principals FOR SELECT TO rf_api
          USING (issuer = current_setting('app.issuer', true) AND subject = current_setting('app.subject', true));
        CREATE POLICY identity_lookup ON memberships FOR SELECT TO rf_api
          USING (EXISTS (SELECT 1 FROM principals p
                         WHERE p.tenant_id = memberships.tenant_id AND p.id = memberships.principal_id
                           AND p.issuer = current_setting('app.issuer', true)
                           AND p.subject = current_setting('app.subject', true)));
        CREATE POLICY identity_lookup ON tenants FOR SELECT TO rf_api
          USING (EXISTS (SELECT 1 FROM principals p
                         WHERE p.tenant_id = tenants.id
                           AND p.issuer = current_setting('app.issuer', true)
                           AND p.subject = current_setting('app.subject', true)))
    """)
    op.execute("ALTER TABLE principals DROP CONSTRAINT principals_identity_nonempty")
    op.execute("DROP TABLE budget_reservations")
    # The rf_backup grants of 0003 stay: sequences, default privileges and the table list are removed here.
    op.execute("""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rf_backup') THEN
            REVOKE SELECT ON ALL SEQUENCES IN SCHEMA public FROM rf_backup;
            ALTER DEFAULT PRIVILEGES FOR ROLE rf_admin IN SCHEMA public REVOKE SELECT ON TABLES FROM rf_backup;
            ALTER DEFAULT PRIVILEGES FOR ROLE rf_admin IN SCHEMA public REVOKE SELECT ON SEQUENCES FROM rf_backup;
          END IF;
        END
        $$
    """)
