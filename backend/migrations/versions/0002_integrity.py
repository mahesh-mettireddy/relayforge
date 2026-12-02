"""Integrity functions and triggers (DATA-IMM-01, DATA-AUD-01, STM-G/STM-X guards).

Revision ID: 0002_integrity
Revises: 0001_tables
"""
from pathlib import Path

from alembic import op

revision = "0002_integrity"
down_revision = "0001_tables"
branch_labels = None
depends_on = None

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"

FUNCTIONS = [
    "rf_retention_delete_allowed(jsonb)", "rf_immutable()", "rf_no_truncate()", "rf_restrict_update()",
    "rf_contract_revision_guard()", "rf_request_state_guard()", "rf_run_terminal_guard()",
    "rf_run_terminal_effects()", "rf_action_mode_guard()", "rf_intent_hash_guard()",
    "rf_receipt_verifier_guard()", "rf_reconciliation_attestation_guard()", "rf_blob_size_guard()",
]


def upgrade() -> None:
    op.get_bind().connection.cursor().execute((SQL_DIR / "0002_integrity.sql").read_text(encoding="utf-8"))


def downgrade() -> None:
    for fn in FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {fn} CASCADE")
