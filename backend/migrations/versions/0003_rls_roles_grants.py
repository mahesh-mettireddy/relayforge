"""Roles, row level security and the grant matrix (DATA-RLS-01..09, DATA-ROL-01..05).

Revision ID: 0003_rls_roles_grants
Revises: 0002_integrity

The grant specification below is written from the matrix in docs/DATA_MODEL.md section 7. It is
deliberately independent of the expected manifest in tests/security/expectations.py, which the
grant test compares against the live catalog (DATA-ROL-04).
"""
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0003_rls_roles_grants"
down_revision = "0002_integrity"
branch_labels = None
depends_on = None

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"

API, WORKER, RELAY, GRADER = "rf_api", "rf_worker", "rf_relay", "rf_grader"
ROLES = (API, WORKER, RELAY, GRADER)

# "*" for UPDATE means every column except the primary key, created_at, generated and identity columns.
ALL = "*"

IDENTITY = ["principals", "memberships", "grants", "sessions", "workspace_settings"]
CONFIG = ["connector_instances", "connector_revisions", "capabilities", "contracts", "contract_revisions",
          "contract_revision_capabilities", "prompt_versions", "model_profiles", "policy_versions", "privacy_versions"]
RUN_PLAN = ["plan_revisions", "steps", "step_dependencies", "model_calls", "context_envelopes", "transition_keys"]
ACTIONS = ["action_proposals", "action_intents", "action_attempts", "receipts", "resource_reservations"]

OUTBOX_RELAY_COLUMNS = [
    "tenant_id", "id", "run_id", "subject_type", "subject_id", "ordinal", "kind", "workflow_id", "command_id", "ref_id",
    "payload", "state", "attempt", "next_attempt_at", "lease_owner", "lease_expires_at", "claim_generation",
    "delivered_at", "delivery_note", "last_error_code",
]
OUTBOX_RELAY_UPDATE = [
    "state", "attempt", "next_attempt_at", "lease_owner", "lease_expires_at", "claim_generation", "delivered_at",
    "delivery_note", "last_error_code",
]
RUNS_WORKER_EXCLUDED = ("id", "tenant_id", "workflow_id", "submission_operation", "submission_key", "request_hash",
                        "requested_by", "created_at")


class Except(list):
    """UPDATE on every column except the listed ones."""


# (tables, role, select, insert, update). select/update: None, ALL, or a column list. insert: bool.
GRANTS = [
    (["tenants"], API, ALL, False, ["revocation_epoch", "last_event_sequence", "revision", "updated_at"]),
    (["tenants"], WORKER, ALL, False, ["revocation_epoch", "last_event_sequence", "updated_at"]),
    (IDENTITY, API, ALL, True, ALL),
    (IDENTITY, WORKER, ALL, False, None),
    (["idempotency_keys"], API, ALL, True, ALL),
    (CONFIG, API, ALL, True, None),
    (CONFIG, WORKER, ALL, False, None),
    (["contract_revisions", "capabilities"], GRADER, ALL, False, None),
    (["contract_revisions"], API, None, False, ALL),
    (["connector_revisions"], API, None, False,
     ["lifecycle_state", "revoked_by", "revoked_at", "revoke_reason", "updated_at"]),
    # Pointer updates that the matrix does not list but reconfiguration and publish need (reported as a deviation).
    (["connector_instances"], API, None, False, ["current_revision_id", "updated_at", "revision"]),
    (["contracts"], API, None, False, ["latest_published_revision_id", "updated_at", "revision"]),
    (["connector_revisions"], WORKER, None, False, ["lifecycle_state", "validated_at", "updated_at"]),
    (["connector_health"], API, ALL, False, None),
    (["connector_health"], WORKER, ALL, True, ALL),
    (["validation_reports"], API, ALL, True, None),
    (["validation_reports"], WORKER, ALL, False, ["outcome", "checks", "not_tested", "finished_at", "artifact_id"]),
    (["dependency_versions", "invalidation_log"], API, ALL, True, ALL),
    (["dependency_versions", "invalidation_log"], WORKER, ALL, True, ALL),
    (["entities", "entity_revisions"], API, ALL, False, None),
    (["entities"], WORKER, ALL, True, ALL),
    (["entity_revisions"], WORKER, ALL, True, ["lifecycle", "legal_hold"]),
    (["runs"], API, ALL, True,
     ["command_seq_next", "last_event_sequence", "pause_requested", "cancel_requested_at", "cancel_reason", "updated_at"]),
    (["runs"], WORKER, ALL, False, Except(RUNS_WORKER_EXCLUDED)),
    (RUN_PLAN, API, ALL, False, None),
    (RUN_PLAN, WORKER, ALL, True, None),
    (["steps"], WORKER, None, False, ["state", "expected_versions", "updated_at", "revision"]),
    (["context_envelopes"], WORKER, None, False,
     ["input_tokens", "input_tokens_state", "invalidated_at", "invalidation_reason"]),
    (["model_calls"], WORKER, None, False,
     ["outcome", "failure_code", "input_tokens", "input_tokens_state", "output_tokens", "output_tokens_state",
      "cached_tokens", "reasoning_tokens", "cost_amount", "cost_currency", "cost_state", "latency_ms", "finished_at"]),
    (["run_budgets"], API, ALL, True, None),
    (["run_budgets"], WORKER, ALL, False, ALL),
    (["run_clarifications"], API, ALL, False, None),
    (["run_clarifications"], WORKER, ALL, True, ALL),
    (["run_capability_revocations"], API, ALL, True, None),
    (["run_capability_revocations"], WORKER, ALL, False, ["applied_at"]),
    (["commands"], API, ALL, True, None),
    (["commands"], WORKER, ALL, False, ["state", "resolved_at", "reject_reason_code"]),
    (["commands"], RELAY, ["tenant_id", "id", "run_id", "command_id", "state"], False, ["state", "delivered_at"]),
    (["relay_command_status"], RELAY, ALL, False, None),
    (["outbox"], API, None, True, None),
    (["outbox"], WORKER, ALL, True, None),
    (["outbox"], RELAY, OUTBOX_RELAY_COLUMNS, False, OUTBOX_RELAY_UPDATE),
    (["reconciliations"], API, ALL, True, None),
    (["reconciliations"], WORKER, ALL, False, ["state", "resolution_basis", "resolved_at", "reject_reason_code"]),
    (["reconciliations"], RELAY, ["tenant_id", "id", "action_id", "state"], False, ["state"]),
    (["reconcile_queue"], API, None, True, None),
    (["reconcile_queue"], WORKER, ALL, True, ALL),
    (ACTIONS, API, ALL, False, None),
    (ACTIONS, WORKER, ALL, True, ALL),
    (["approvals"], API, ALL, False, ["status", "reason_code", "revision", "updated_at"]),
    (["approvals"], WORKER, ALL, True, ALL),
    (["approval_decisions"], API, ALL, True, None),
    (["approval_decisions"], WORKER, ALL, True, None),
    (["artifacts", "artifact_blobs"], API, ALL, True, None),
    (["artifacts", "artifact_blobs"], WORKER, ALL, True, None),
    (["artifacts", "artifact_blobs"], GRADER, ALL, False, None),
    (["tenant_storage_usage"], API, ALL, True, ALL),
    (["tenant_storage_usage"], WORKER, ALL, True, ALL),
    (["eval_datasets", "eval_cases"], API, ALL, True, None),
    (["eval_datasets", "eval_cases"], WORKER, ALL, False, None),
    (["eval_datasets", "eval_cases"], GRADER, ALL, False, None),
    (["eval_runs"], API, ALL, True, None),
    (["eval_runs"], WORKER, ALL, False, ["state", "started_at", "finished_at", "write_count"]),
    (["eval_runs"], GRADER, ALL, False, ["summary"]),
    (["eval_results"], API, ALL, False, None),
    (["eval_results"], WORKER, ALL, False, None),
    (["eval_results"], GRADER, ALL, True, None),
    (["feedback"], API, ALL, True, ALL),
    (["feedback"], WORKER, ALL, False, None),
    (["activations", "activation_capabilities"], API, ALL, True, ALL),
    (["activations", "activation_capabilities"], WORKER, ALL, False, None),
    (["activations"], WORKER, None, False, ["status", "stale_reason"]),
    (["run_events", "tenant_events", "audit_events"], API, ALL, True, None),
    (["run_events", "tenant_events", "audit_events"], WORKER, ALL, True, None),
    (["security_audit_events"], API, None, True, None),
    (["security_audit_events"], WORKER, None, True, None),
    (["audit_exports"], API, ALL, True, None),
    (["audit_exports"], WORKER, ALL, False, ALL),
]


def _columns(bind, table: str) -> list[dict]:
    rows = bind.execute(
        sa.text(
            """
            SELECT c.column_name, c.is_generated = 'ALWAYS' OR c.is_identity = 'YES' AS generated,
                   EXISTS (SELECT 1 FROM information_schema.key_column_usage k
                           JOIN information_schema.table_constraints tc
                             ON tc.constraint_name = k.constraint_name AND tc.table_schema = k.table_schema
                           WHERE tc.constraint_type = 'PRIMARY KEY' AND k.table_schema = c.table_schema
                             AND k.table_name = c.table_name AND k.column_name = c.column_name) AS pk
            FROM information_schema.columns c
            WHERE c.table_schema = 'public' AND c.table_name = :t ORDER BY c.ordinal_position
            """
        ),
        {"t": table},
    ).mappings()
    return [dict(r) for r in rows]


def _column_list(bind, table: str, spec) -> list[str]:
    cols = _columns(bind, table)
    if isinstance(spec, Except):
        return [c["column_name"] for c in cols if c["column_name"] not in spec and not c["generated"]]
    if spec == ALL:
        return [c["column_name"] for c in cols if not (c["pk"] or c["generated"] or c["column_name"] == "created_at")]
    return list(spec)


def _quote(names: list[str]) -> str:
    return ", ".join(f'"{n}"' for n in names)


def _apply_grants(bind) -> None:
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC")
    op.execute("REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM PUBLIC")
    op.execute("REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC")
    for role in ROLES:
        op.execute(f"GRANT USAGE ON SCHEMA public TO {role}")
        op.execute(f"GRANT EXECUTE ON FUNCTION rf_current_tenant() TO {role}")
        op.execute(f"GRANT SELECT ON alembic_version TO {role}")  # readiness check of the supported schema range
    for tables, role, select, insert, update in GRANTS:
        for table in tables:
            if select == ALL:
                op.execute(f'GRANT SELECT ON "{table}" TO {role}')
            elif select:
                op.execute(f'GRANT SELECT ({_quote(list(select))}) ON "{table}" TO {role}')
            if insert:
                op.execute(f'GRANT INSERT ON "{table}" TO {role}')
            if update is not None:
                cols = _column_list(bind, table, update)
                if cols:
                    op.execute(f'GRANT UPDATE ({_quote(cols)}) ON "{table}" TO {role}')
    # rf_backup (DATA-ROL-01): read-only, created by the deployment bootstrap because BYPASSRLS needs a superuser.
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rf_backup') THEN
            GRANT USAGE ON SCHEMA public TO rf_backup;
            GRANT SELECT ON ALL TABLES IN SCHEMA public TO rf_backup;
          END IF;
        END
        $$
        """
    )


def upgrade() -> None:
    bind = op.get_bind()
    bind.connection.cursor().execute((SQL_DIR / "0003_rls.sql").read_text(encoding="utf-8"))
    _apply_grants(bind)


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS relay_command_status")
    op.execute(
        """
        DO $$
        DECLARE p record;
        BEGIN
          FOR p IN SELECT schemaname, tablename, policyname FROM pg_policies WHERE schemaname = 'public' LOOP
            EXECUTE format('DROP POLICY %I ON %I.%I', p.policyname, p.schemaname, p.tablename);
          END LOOP;
          FOR p IN SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relrowsecurity LOOP
            EXECUTE format('ALTER TABLE %I NO FORCE ROW LEVEL SECURITY', p.relname);
            EXECUTE format('ALTER TABLE %I DISABLE ROW LEVEL SECURITY', p.relname);
          END LOOP;
        END
        $$
        """
    )
    for role in ROLES:
        op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {role}")
        op.execute(f"REVOKE ALL ON SCHEMA public FROM {role}")
    op.execute("DROP FUNCTION IF EXISTS rf_current_tenant()")
