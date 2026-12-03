"""Expected catalog of the production schema, written from docs/DATA_MODEL.md and not from the migrations.

* TABLE_TIERS: section 3.0 inventory (DATA-GEN-13, DATA-T01..T60).
* GRANTS: the grant matrix of section 7 (DATA-ROL-04 manifest, includes rf_grader).
  Per (role, table): S = SELECT, I = INSERT, U = UPDATE.
  S and U values: None (no privilege), "ALL" (every column), "MUTABLE" (every column except the primary key,
  created_at and generated or identity columns), ("EXCEPT", [...]) or an explicit column list.
Where the matrix says only "S, I, U" without columns, the expectation is MUTABLE: a service role never rewrites a
primary key or a creation time.
"""
from typing import Any

TABLE_TIERS: dict[str, str] = {
    "tenants": "L1", "principals": "L1", "memberships": "L1", "grants": "L1", "sessions": "L1",
    "workspace_settings": "L1", "idempotency_keys": "L1", "connector_instances": "L1", "connector_revisions": "L1",
    "connector_health": "L1", "capabilities": "L1", "validation_reports": "L1", "contracts": "L1",
    "contract_revisions": "L1", "contract_revision_capabilities": "L1", "prompt_versions": "L1",
    "model_profiles": "L1", "policy_versions": "L1", "privacy_versions": "L1", "dependency_versions": "L1",
    "invalidation_log": "L1", "entities": "L1", "entity_revisions": "L1", "runs": "L1", "plan_revisions": "L1",
    "steps": "L1", "step_dependencies": "L1", "run_budgets": "L1", "model_calls": "L1", "commands": "L1",
    "outbox": "L1", "reconciliations": "L2", "action_proposals": "L1", "action_intents": "L1",
    "action_attempts": "L1", "receipts": "L1", "resource_reservations": "L2", "approvals": "L2",
    "approval_decisions": "L2", "artifacts": "L1", "artifact_blobs": "L1", "tenant_storage_usage": "P1",
    "eval_datasets": "L1", "eval_cases": "L1", "eval_runs": "L1", "eval_results": "L1", "activations": "L2",
    "activation_capabilities": "L2", "run_events": "L1", "audit_events": "L1", "feedback": "L3",
    "retention_jobs": "L3", "audit_exports": "L3", "run_clarifications": "L1", "transition_keys": "L1",
    "context_envelopes": "L1", "run_capability_revocations": "L1", "tenant_events": "L1", "reconcile_queue": "L1",
    "security_audit_events": "L1", "budget_reservations": "L1",
    "recovery_mode": "L2", "recovery_mode_events": "L2",
}
# DATA-RLS-01. recovery_mode (RF-B09) has row level security with its own policy (recovery_scope: the platform row and the
# current tenant's row) and column-restricted SELECT, so it is not in TENANT_TABLES (no tenant_isolation policy).
# recovery_mode_events keeps a tenant_id scope column, so it has ENABLE and FORCE row level security with no policy at all:
# default deny for every role without BYPASSRLS, on top of having no grant for any service role.
# security_audit_events has no tenant_id column (DATA-RLS-01 covers tables that have one) and alembic_version is not data.
TABLES_WITHOUT_RLS = {"security_audit_events", "alembic_version"}  # DATA-RLS-01, neither has a tenant_id column
SCOPE_ID_TABLES = {"recovery_mode_events"}  # tenant_id column, forced RLS, no policy
RECOVERY_RLS_TABLES = {"recovery_mode"}
RLS_DENY_ALL_TABLES = {"recovery_mode_events"}  # forced RLS and zero policies
RECOVERY_READ_COLUMNS = ["tenant_id", "state", "revision"]
TENANT_TABLES = sorted(t for t in TABLE_TIERS
                       if t not in TABLES_WITHOUT_RLS | RECOVERY_RLS_TABLES | RLS_DENY_ALL_TABLES)  # 60, includes tenants

SERVICE_ROLES = ("rf_api", "rf_worker", "rf_relay", "rf_grader")

IDENTITY = ["principals", "memberships", "grants", "sessions", "workspace_settings"]
CONFIG = ["connector_instances", "connector_revisions", "capabilities", "contracts", "contract_revisions",
          "contract_revision_capabilities", "prompt_versions", "model_profiles", "policy_versions", "privacy_versions"]
PLAN_GROUP = ["plan_revisions", "steps", "step_dependencies", "model_calls", "context_envelopes", "transition_keys"]
ACTION_GROUP = ["action_proposals", "action_intents", "action_attempts", "receipts", "resource_reservations"]

# (role, [tables], S, I, U)
_RULES: list[tuple[str, list[str], Any, bool, Any]] = [
    ("rf_api", ["tenants"], "ALL", False, ["revocation_epoch", "last_event_sequence", "revision", "updated_at"]),
    ("rf_worker", ["tenants"], "ALL", False, ["revocation_epoch", "last_event_sequence", "updated_at"]),
    ("rf_api", IDENTITY, "ALL", True, "MUTABLE"),
    ("rf_worker", IDENTITY, "ALL", False, None),
    ("rf_api", ["idempotency_keys"], "ALL", True, "MUTABLE"),
    ("rf_api", CONFIG, "ALL", True, None),
    ("rf_worker", CONFIG, "ALL", False, None),
    ("rf_grader", ["contract_revisions", "capabilities"], "ALL", False, None),
    ("rf_api", ["contract_revisions"], "ALL", True, "MUTABLE"),
    ("rf_api", ["connector_revisions"], "ALL", True,
     ["lifecycle_state", "revoked_by", "revoked_at", "revoke_reason", "updated_at"]),
    ("rf_worker", ["connector_revisions"], "ALL", False, ["lifecycle_state", "validated_at", "updated_at"]),
    # Narrow pointer updates the matrix omits but reconfiguration and publish need. Reported as a deviation.
    ("rf_api", ["connector_instances"], "ALL", True, ["current_revision_id", "updated_at", "revision"]),
    ("rf_api", ["contracts"], "ALL", True, ["latest_published_revision_id", "updated_at", "revision"]),
    ("rf_api", ["connector_health"], "ALL", False, None),
    ("rf_worker", ["connector_health"], "ALL", True, "MUTABLE"),
    ("rf_api", ["validation_reports"], "ALL", True, None),
    ("rf_worker", ["validation_reports"], "ALL", False, ["outcome", "checks", "not_tested", "finished_at", "artifact_id"]),
    ("rf_api", ["dependency_versions", "invalidation_log"], "ALL", True, "MUTABLE"),
    ("rf_worker", ["dependency_versions", "invalidation_log"], "ALL", True, "MUTABLE"),
    ("rf_api", ["entities", "entity_revisions"], "ALL", False, None),
    ("rf_worker", ["entities"], "ALL", True, "MUTABLE"),
    ("rf_worker", ["entity_revisions"], "ALL", True, ["lifecycle", "legal_hold"]),
    ("rf_api", ["runs"], "ALL", True,
     ["command_seq_next", "last_event_sequence", "pause_requested", "cancel_requested_at", "cancel_reason", "updated_at"]),
    ("rf_worker", ["runs"], "ALL", False,
     ("EXCEPT", ["id", "tenant_id", "workflow_id", "submission_operation", "submission_key", "request_hash",
                 "requested_by", "created_at"])),
    ("rf_api", PLAN_GROUP, "ALL", False, None),
    ("rf_worker", PLAN_GROUP, "ALL", True, None),
    ("rf_worker", ["steps"], "ALL", True, ["state", "expected_versions", "updated_at", "revision"]),
    ("rf_worker", ["context_envelopes"], "ALL", True,
     ["input_tokens", "input_tokens_state", "invalidated_at", "invalidation_reason"]),
    ("rf_worker", ["model_calls"], "ALL", True,
     ["outcome", "failure_code", "input_tokens", "input_tokens_state", "output_tokens", "output_tokens_state",
      "cached_tokens", "reasoning_tokens", "cost_amount", "cost_currency", "cost_state", "latency_ms", "finished_at"]),
    ("rf_api", ["run_budgets"], "ALL", True, None),
    ("rf_worker", ["run_budgets"], "ALL", False, "MUTABLE"),
    # RF-B01: the reservation ledger. The worker writes it, the API reads it, nobody deletes.
    ("rf_api", ["budget_reservations"], "ALL", False, None),
    ("rf_worker", ["budget_reservations"], "ALL", True, ["state", "charged", "unknown_usage", "settled_at", "updated_at"]),
    ("rf_api", ["run_clarifications"], "ALL", False, None),
    ("rf_worker", ["run_clarifications"], "ALL", True, "MUTABLE"),
    ("rf_api", ["run_capability_revocations"], "ALL", True, None),
    ("rf_worker", ["run_capability_revocations"], "ALL", False, ["applied_at"]),
    ("rf_api", ["commands"], "ALL", True, None),
    ("rf_worker", ["commands"], "ALL", False, ["state", "resolved_at", "reject_reason_code"]),
    ("rf_relay", ["commands"], ["tenant_id", "id", "run_id", "command_id", "state"], False, ["state", "delivered_at"]),
    ("rf_relay", ["relay_command_status"], "ALL", False, None),
    ("rf_api", ["outbox"], None, True, None),
    ("rf_worker", ["outbox"], "ALL", True, None),
    ("rf_relay", ["outbox"],
     ["tenant_id", "id", "run_id", "subject_type", "subject_id", "ordinal", "kind", "workflow_id", "command_id", "ref_id",
      "payload", "state", "attempt", "next_attempt_at", "lease_owner", "lease_expires_at", "claim_generation",
      "delivered_at", "delivery_note", "last_error_code"], False,
     ["state", "attempt", "next_attempt_at", "lease_owner", "lease_expires_at", "claim_generation", "delivered_at",
      "delivery_note", "last_error_code"]),
    ("rf_api", ["reconciliations"], "ALL", True, None),
    ("rf_worker", ["reconciliations"], "ALL", False, ["state", "resolution_basis", "resolved_at", "reject_reason_code"]),
    ("rf_relay", ["reconciliations"], ["tenant_id", "id", "action_id", "state"], False, ["state"]),
    ("rf_api", ["reconcile_queue"], None, True, None),
    ("rf_worker", ["reconcile_queue"], "ALL", True, "MUTABLE"),
    ("rf_api", ACTION_GROUP, "ALL", False, None),
    ("rf_worker", ACTION_GROUP, "ALL", True, "MUTABLE"),
    ("rf_api", ["approvals"], "ALL", False, ["status", "reason_code", "revision", "updated_at"]),
    # V2-N01: the worker moves the status and consumes, it never rewrites what an approval is bound to.
    ("rf_worker", ["approvals"], "ALL", True,
     ["status", "reason_code", "consumed_logical_action_id", "consumed_at", "revision", "updated_at"]),
    ("rf_api", ["approval_decisions"], "ALL", True, None),
    ("rf_worker", ["approval_decisions"], "ALL", True, None),
    ("rf_api", ["artifacts", "artifact_blobs"], "ALL", True, None),
    ("rf_worker", ["artifacts", "artifact_blobs"], "ALL", True, None),
    ("rf_grader", ["artifacts", "artifact_blobs"], "ALL", False, None),
    ("rf_api", ["tenant_storage_usage"], "ALL", True, "MUTABLE"),
    ("rf_worker", ["tenant_storage_usage"], "ALL", True, "MUTABLE"),
    ("rf_api", ["eval_datasets", "eval_cases"], "ALL", True, None),
    ("rf_worker", ["eval_datasets", "eval_cases"], "ALL", False, None),
    ("rf_grader", ["eval_datasets", "eval_cases"], "ALL", False, None),
    ("rf_api", ["eval_runs"], "ALL", True, None),
    ("rf_worker", ["eval_runs"], "ALL", False, ["state", "started_at", "finished_at", "write_count"]),
    ("rf_grader", ["eval_runs"], "ALL", False, ["summary"]),
    ("rf_api", ["eval_results"], "ALL", False, None),
    ("rf_worker", ["eval_results"], "ALL", False, None),
    ("rf_grader", ["eval_results"], "ALL", True, None),
    ("rf_api", ["feedback"], "ALL", True, "MUTABLE"),
    ("rf_worker", ["feedback"], "ALL", False, None),
    ("rf_api", ["activations", "activation_capabilities"], "ALL", True, "MUTABLE"),
    ("rf_worker", ["activations", "activation_capabilities"], "ALL", False, None),
    ("rf_worker", ["activations"], "ALL", False, ["status", "stale_reason"]),
    ("rf_api", ["run_events", "tenant_events", "audit_events"], "ALL", True, None),
    ("rf_worker", ["run_events", "tenant_events", "audit_events"], "ALL", True, None),
    ("rf_api", ["security_audit_events"], None, True, None),
    ("rf_worker", ["security_audit_events"], None, True, None),
    ("rf_api", ["audit_exports"], "ALL", True, None),
    ("rf_worker", ["audit_exports"], "ALL", False, "MUTABLE"),
    # RF-B09: the claiming worker and the admission path read the state columns of the platform row and their own tenant's
    # row. The relay never dispatches and never reads it. Nobody but rf_admin writes it, so rf_worker and rf_api hold no
    # INSERT or UPDATE. Operator, backup and reason columns and recovery_mode_events: rf_admin only.
    ("rf_api", ["recovery_mode"], RECOVERY_READ_COLUMNS, False, None),
    ("rf_worker", ["recovery_mode"], RECOVERY_READ_COLUMNS, False, None),
    # retention_jobs: no service role has any privilege.
]
# readiness checks read the schema version
_VERSION_READERS = [(r, ["alembic_version"], "ALL", False, None) for r in SERVICE_ROLES]


def expected_grants() -> dict[tuple[str, str], dict[str, Any]]:
    """Merge the rules into {(role, table): {"S": ..., "I": bool, "U": ...}}. Later rules widen earlier ones."""
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for role, tables, s, i, u in [*_RULES, *_VERSION_READERS]:
        for table in tables:
            cur = out.setdefault((role, table), {"S": None, "I": False, "U": None})
            if s is not None:
                cur["S"] = s
            cur["I"] = cur["I"] or i
            if u is not None:
                cur["U"] = u
    return out
