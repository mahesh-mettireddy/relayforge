"""Tables, constraints and indexes (DATA-T01..T60).

Revision ID: 0001_tables
Revises:
"""
from pathlib import Path

from alembic import op

revision = "0001_tables"
down_revision = None
branch_labels = None
depends_on = None

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"

PREFLIGHT = """
DO $$
BEGIN
  IF current_user <> 'rf_admin' THEN
    RAISE EXCEPTION 'migrations must run as rf_admin, not %', current_user;
  END IF;
  IF NOT (SELECT rolbypassrls FROM pg_roles WHERE rolname = 'rf_admin') THEN
    RAISE EXCEPTION 'rf_admin must have BYPASSRLS (DATA-ROL-01)';
  END IF;
END
$$;
"""

TABLES = [
    "tenants", "principals", "memberships", "grants", "sessions", "workspace_settings", "idempotency_keys",
    "connector_instances", "connector_revisions", "connector_health", "capabilities", "validation_reports",
    "contracts", "contract_revisions", "contract_revision_capabilities", "prompt_versions", "model_profiles",
    "policy_versions", "privacy_versions", "dependency_versions", "invalidation_log", "entities",
    "entity_revisions", "runs", "plan_revisions", "steps", "step_dependencies", "run_budgets", "model_calls",
    "commands", "outbox", "reconciliations", "action_proposals", "action_intents", "action_attempts", "receipts",
    "resource_reservations", "approvals", "approval_decisions", "artifacts", "artifact_blobs",
    "tenant_storage_usage", "eval_datasets", "eval_cases", "eval_runs", "eval_results", "activations",
    "activation_capabilities", "run_events", "audit_events", "feedback", "retention_jobs", "audit_exports",
    "run_clarifications", "transition_keys", "context_envelopes", "run_capability_revocations", "tenant_events",
    "reconcile_queue", "security_audit_events",
]


def _execute_script(name: str) -> None:
    cursor = op.get_bind().connection.cursor()
    cursor.execute((SQL_DIR / name).read_text(encoding="utf-8"))


def upgrade() -> None:
    cursor = op.get_bind().connection.cursor()
    cursor.execute(PREFLIGHT)
    _execute_script("0001_tables.sql")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS " + ", ".join(TABLES) + " CASCADE")
