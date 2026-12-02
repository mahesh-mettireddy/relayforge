"""Read-only SQL for the post-restore checks (DEP-RB-03 restore steps 4b, 4f, 4a).

Run them as a role that bypasses RLS (rf_backup or the restore role) against the restored database, never
against the live one. Column and state names come from backend/migrations/sql/0001_tables.sql.
"""

CHECKS: list[tuple[str, str, str]] = [
    (
        "outbox_state_summary",
        "Outbox rows by state. DELIVERED rows were delivered before the backup and MUST NOT be sent again.",
        "SELECT state, count(*) FROM outbox GROUP BY state ORDER BY state",
    ),
    (
        "outbox_would_redeliver_command",
        "Undelivered SIGNAL_COMMAND outbox rows whose command is already DELIVERED, APPLIED or REJECTED. "
        "Expected: zero rows, otherwise the relay would signal an already handled command (dedupe is by command_id, T15).",
        "SELECT o.tenant_id, o.id AS outbox_id, o.run_id, o.command_id, c.state AS command_state "
        "FROM outbox o JOIN commands c ON c.tenant_id = o.tenant_id AND c.run_id = o.run_id AND c.command_id = o.command_id "
        "WHERE o.kind = 'SIGNAL_COMMAND' AND o.state <> 'DELIVERED' AND c.state IN ('DELIVERED','APPLIED','REJECTED')",
    ),
    (
        "outbox_duplicate_command_rows",
        "More than one SIGNAL_COMMAND outbox row for the same command_id. Expected: zero rows.",
        "SELECT tenant_id, run_id, command_id, count(*) AS outbox_rows FROM outbox "
        "WHERE kind = 'SIGNAL_COMMAND' AND command_id IS NOT NULL GROUP BY tenant_id, run_id, command_id HAVING count(*) > 1",
    ),
    (
        "commands_delivered_not_applied",
        "Commands signalled but not applied at backup time. The reconciliation sweep (COMMAND_UNAPPLIED) owns these.",
        "SELECT tenant_id, run_id, command_id, command_type, state, delivered_at FROM commands WHERE state = 'DELIVERED'",
    ),
    (
        "action_intents_claimed",
        "Action intents with an open dispatch claim. Never retry a non-idempotent unknown write automatically (INV-13).",
        "SELECT tenant_id, action_id, dispatch_state, claim_generation, claimed_by, claimed_at FROM action_intents "
        "WHERE dispatch_state = 'CLAIMED'",
    ),
    (
        "action_attempts_unresolved",
        "Attempts in CLAIMED or UNKNOWN. Read the external state through the independent read capability. "
        "Do not record success without evidence (INV-12).",
        "SELECT tenant_id, action_id, attempt_no, state, started_at, external_reference FROM action_attempts "
        "WHERE state IN ('CLAIMED','UNKNOWN')",
    ),
    (
        "runs_needing_reconciliation",
        "Runs in NEEDS_RECONCILIATION. List them for the reconciliation workflow.",
        "SELECT tenant_id, id AS run_id, status, workflow_id, updated_at FROM runs WHERE status = 'NEEDS_RECONCILIATION'",
    ),
    (
        "reconcile_queue_open",
        "Open reconciliation queue entries restored from the backup.",
        "SELECT subject_type, count(*) FROM reconcile_queue WHERE done_at IS NULL GROUP BY subject_type ORDER BY 1",
    ),
    (
        "retention_jobs_since_backup",
        "Retention and erasure jobs. Jobs VERIFIED after the backup time must be re-applied by hand (RET-10 limitation): "
        "compare with the erasure log outside this database.",
        "SELECT tenant_id, id AS job_id, retention_class, target_type, state, verified_at FROM retention_jobs "
        "ORDER BY verified_at NULLS FIRST",
    ),
    (
        "rls_enabled_and_forced",
        "Tables with tenant_id that do not have RLS enabled and forced. Expected: zero rows (DATA-RLS-01).",
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = 'public' AND c.relkind = 'r' AND (c.relname = 'tenants' OR EXISTS ("
        "SELECT 1 FROM information_schema.columns k WHERE k.table_schema = 'public' AND k.table_name = c.relname "
        "AND k.column_name = 'tenant_id')) AND NOT (c.relrowsecurity AND c.relforcerowsecurity) ORDER BY 1",
    ),
]

RLS_CHECK_SQL = dict((n, s) for n, _, s in CHECKS)["rls_enabled_and_forced"]
