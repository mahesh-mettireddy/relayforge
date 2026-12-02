"""Composition root of the retention process (D-A04, TASK-46). A run-to-completion job for a scheduler.

Each invocation does three things and exits:
1. schedule: for every ACTIVE tenant, create the purge jobs its `workspace_settings.retention_days` calls for;
2. run: execute every scheduled, interrupted or retryable retention job as rf_admin;
3. exports: execute every REQUESTED or interrupted audit export as rf_worker, tenant by tenant.

Credentials come from the environment, never from arguments:
  RELAYFORGE_RETENTION_ADMIN_DSN   rf_admin, mounted only into this job (DATA-ROL-01)
  RELAYFORGE_RETENTION_WORKER_DSN  rf_worker, used for exports so row level security applies
`python -m relayforge.entrypoints.retention erase TENANT_ID EXPORT_ID` schedules and runs the erasure of one
tenant in DELETING state. It needs a READY export (export-for-deletion), and it skips and reports
legal-hold artifacts.
Exit code 0: nothing failed. 1: at least one job or export ended FAILED. 2: configuration missing.
"""

import logging
import os
import sys
from datetime import UTC, datetime
from uuid import UUID

import psycopg

from relayforge.infrastructure.retention import AuditExportRunner, RetentionRunner
from relayforge.infrastructure.retention.plan import RetentionError, erasure_spec, plan_scheduled_jobs

log = logging.getLogger("relayforge.retention")


def _erase(runner: RetentionRunner, tenant_arg: str, export_arg: str) -> int:
    try:
        spec = erasure_spec(UUID(tenant_arg), UUID(export_arg))
        runner.schedule(spec)
        outcome = runner.run(spec.tenant_id, spec.job_id)
    except (ValueError, RetentionError) as exc:
        log.error("erasure not run code=%s", getattr(exc, "code", "INVALID_ARGUMENT"))
        return 1
    log.info(
        "erasure job=%s state=%s rows=%d skipped_legal_hold=%d",
        outcome.job_id,
        outcome.state,
        outcome.rows_affected,
        outcome.skipped_legal_hold,
    )
    return 0 if outcome.state == "VERIFIED" else 1


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    admin_dsn = os.environ.get("RELAYFORGE_RETENTION_ADMIN_DSN")
    worker_dsn = os.environ.get("RELAYFORGE_RETENTION_WORKER_DSN")
    if not admin_dsn or not worker_dsn:
        sys.stderr.write("RELAYFORGE_RETENTION_ADMIN_DSN and RELAYFORGE_RETENTION_WORKER_DSN must be set\n")
        return 2
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    now = datetime.now(UTC)
    runner = RetentionRunner(admin_dsn)
    if args[:1] == ["erase"]:
        if len(args) != 3:
            sys.stderr.write("usage: retention erase TENANT_ID EXPORT_ID\n")
            return 2
        return _erase(runner, args[1], args[2])
    exporter = AuditExportRunner(worker_dsn)
    failed = 0

    with psycopg.connect(admin_dsn) as conn:
        tenants = conn.execute(
            """SELECT t.id, COALESCE(s.retention_days, '{}'::jsonb) FROM tenants t
               LEFT JOIN workspace_settings s ON s.tenant_id = t.id WHERE t.status = 'ACTIVE' ORDER BY t.id"""
        ).fetchall()
        exports = conn.execute(
            "SELECT tenant_id, id FROM audit_exports "
            "WHERE state IN ('REQUESTED','RUNNING') ORDER BY created_at, id"
        ).fetchall()

    for tenant_id, settings in tenants:
        try:
            for spec in plan_scheduled_jobs(tenant_id, settings, now):
                runner.schedule(spec)
        except RetentionError as exc:
            failed += 1
            log.error("retention scheduling failed tenant=%s code=%s", tenant_id, exc.code)

    for tenant_id, job_id in runner.pending():
        try:
            outcome = runner.run(tenant_id, job_id)
        except RetentionError as exc:
            failed += 1
            log.error("retention job not run job=%s code=%s", job_id, exc.code)
            continue
        log.info(
            "retention job=%s state=%s rows=%d skipped_legal_hold=%d",
            job_id,
            outcome.state,
            outcome.rows_affected,
            outcome.skipped_legal_hold,
        )
        failed += outcome.state != "VERIFIED"

    for tenant_id, export_id in exports:
        try:
            result = exporter.run(tenant_id, export_id)
        except RetentionError as exc:
            failed += 1
            log.error("audit export not run export=%s code=%s", export_id, exc.code)
            continue
        log.info("audit export=%s state=%s rows=%s", export_id, result.state, result.row_count)
        failed += result.state == "FAILED"

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
