"""Connector validation activities (STM-C-02..05, TASK-23). Run as rf_worker.

`validation.prepare` locks the report and the revision and makes the revision VALIDATING.
`validation.run_checks`
exercises the real system through a `ValidationTarget` that holds the read credential only.
`validation.finalize`
persists the evidence and applies STM-C-03/04/05 in one transaction: report outcome, lifecycle state,
health and
audit events. SHADOW_READY follows VALIDATED in the same transaction and only when
`shadow_ready_decision` finds
the evidence checks green. Every step is idempotent: a completed report is returned unchanged.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import asdict
from typing import Any

import psycopg
from psycopg.types.json import Jsonb
from temporalio import activity
from temporalio.exceptions import ApplicationError

from relayforge.application.connectors.validation import (
    AUTHENTICATION,
    CONNECTIVITY,
    FAILED,
    INCONCLUSIVE,
    PASSED,
    CapabilityRow,
    CheckNotRun,
    RevisionSnapshot,
    TargetFactory,
    run_validation,
    shadow_ready_decision,
)
from relayforge.application.ports.types import ValidationCheck, ValidationReport
from relayforge.domain.connector import (
    CONNECTOR_TABLE,
    HEALTH_TABLE,
    ConnectorEvent,
    ConnectorState,
    HealthEvent,
    HealthState,
)
from relayforge.domain.errors import InvalidTransition
from relayforge.domain.ids import TenantId
from relayforge.infrastructure.db.tenant_context import tenant_transaction
from relayforge.worker.workflows.validation import (
    FINALIZE_ACTIVITY,
    PREPARE_ACTIVITY,
    RUN_CHECKS_ACTIVITY,
    CheckDTO,
    FinalizeInput,
    PrepareResult,
    ReportDTO,
    ValidationInput,
    ValidationResult,
)

_START_FROM = (ConnectorState.REGISTERED, ConnectorState.FAILED, ConnectorState.STALE)


def _audit(
    conn: Any, tenant_id: uuid.UUID, event_type: str, reason: str | None, data: dict[str, Any]
) -> None:
    conn.execute(
        "INSERT INTO audit_events "
        "(tenant_id, id, occurred_at, event_type, actor_kind, decision, reason_code, data) "
        # clock_timestamp keeps the events of one transaction in order
        "VALUES (%s, %s, clock_timestamp(), %s, 'SYSTEM', 'N_A', %s, %s)",
        (tenant_id, uuid.uuid4(), event_type, reason, Jsonb(data)),
    )


def _set_lifecycle(
    conn: Any, tenant_id: uuid.UUID, revision_id: uuid.UUID, event: ConnectorEvent, current: ConnectorState
) -> ConnectorState:
    """Apply one STM-C row. The target is checked against the table before the UPDATE."""
    target = next(iter(CONNECTOR_TABLE.resolve(current, event).targets))
    stamp = target is ConnectorState.VALIDATED
    conn.execute(
        "UPDATE connector_revisions SET lifecycle_state = %s, updated_at = now(), "
        "validated_at = CASE WHEN %s THEN now() ELSE validated_at END WHERE tenant_id = %s AND id = %s",
        (target.value, stamp, tenant_id, revision_id),
    )
    return target


def _lock_report(conn: Any, tenant_id: uuid.UUID, subject_id: uuid.UUID, ref_id: uuid.UUID | None) -> Any:
    return conn.execute(
        "SELECT id, outcome, config_hash, requested_by FROM validation_reports "
        "WHERE tenant_id = %s AND subject_type = 'CONNECTOR_REVISION' AND subject_id = %s "
        "AND (%s::uuid IS NULL OR id = %s) ORDER BY created_at DESC, id LIMIT 1 FOR UPDATE",
        (tenant_id, subject_id, ref_id, ref_id),
    ).fetchone()


def _complete_report(
    conn: Any,
    tenant_id: uuid.UUID,
    report_id: uuid.UUID,
    outcome: str,
    checks: list[dict[str, Any]],
    not_tested: list[str],
) -> None:
    conn.execute(
        "UPDATE validation_reports SET outcome = %s, checks = %s, not_tested = %s, finished_at = now() "
        "WHERE tenant_id = %s AND id = %s AND outcome = 'PENDING'",
        (outcome, Jsonb(checks), Jsonb(not_tested), tenant_id, report_id),
    )


def prepare(conn: Any, inp: ValidationInput) -> PrepareResult:
    tenant_id = uuid.UUID(inp.tenant_id)
    if inp.subject_type != "CONNECTOR_REVISION" or not inp.subject_id:
        raise ApplicationError("unsupported validation subject", type="NOT_FOUND", non_retryable=True)
    revision_id = uuid.UUID(inp.subject_id)
    ref = uuid.UUID(inp.ref_id) if inp.ref_id else None
    with tenant_transaction(conn, tenant_id):
        report = _lock_report(conn, tenant_id, revision_id, ref)
        if report is None:
            raise ApplicationError("validation report not found", type="NOT_FOUND", non_retryable=True)
        rev = conn.execute(
            "SELECT lifecycle_state FROM connector_revisions WHERE tenant_id = %s AND id = %s FOR UPDATE",
            (tenant_id, revision_id),
        ).fetchone()
        if rev is None:
            raise ApplicationError("connector revision not found", type="NOT_FOUND", non_retryable=True)
        report_id, outcome = report[0], report[1]
        state = ConnectorState(rev[0])
        if outcome != "PENDING":
            return PrepareResult(inp.tenant_id, str(report_id), inp.subject_id, True, outcome, state.value)
        if state in _START_FROM:  # STM-C-02, normally already applied by the API
            state = _set_lifecycle(conn, tenant_id, revision_id, ConnectorEvent.VALIDATE_REQUESTED, state)
            _audit(
                conn,
                tenant_id,
                "connector.validation_started",
                None,
                {"report_id": str(report_id), "revision_id": str(revision_id)},
            )
        if state is not ConnectorState.VALIDATING:
            check = {
                "name": "lifecycle_precondition",
                "passed": False,
                "detail": f"the revision is {state.value}, validation needs VALIDATING",
            }
            _complete_report(conn, tenant_id, report_id, FAILED, [check], [])
            _audit(
                conn,
                tenant_id,
                "connector.validation_failed",
                "STATE_CONFLICT",
                {"report_id": str(report_id), "revision_id": str(revision_id), "outcome": FAILED},
            )
            return PrepareResult(inp.tenant_id, str(report_id), inp.subject_id, True, FAILED, state.value)
        return PrepareResult(inp.tenant_id, str(report_id), inp.subject_id, False, "PENDING", state.value)


def load_snapshot(
    conn: Any, tenant_id: uuid.UUID, revision_id: uuid.UUID, report_id: uuid.UUID
) -> RevisionSnapshot:
    with tenant_transaction(conn, tenant_id):
        rev = conn.execute(
            "SELECT r.connector_id, i.protocol, r.lifecycle_state, r.manifest, r.config_hash, "
            "r.read_secret_ref, r.write_secret_ref FROM connector_revisions r "
            "JOIN connector_instances i ON i.tenant_id = r.tenant_id AND i.id = r.connector_id "
            "WHERE r.tenant_id = %s AND r.id = %s",
            (tenant_id, revision_id),
        ).fetchone()
        if rev is None:
            raise ApplicationError("connector revision not found", type="NOT_FOUND", non_retryable=True)
        by = conn.execute(
            "SELECT requested_by FROM validation_reports WHERE tenant_id = %s AND id = %s",
            (tenant_id, report_id),
        ).fetchone()
        if by is None:
            raise ApplicationError("validation report not found", type="NOT_FOUND", non_retryable=True)
        caps = conn.execute(
            "SELECT id, capability_key, capability_version, effect_class, credential_class FROM capabilities "
            "WHERE tenant_id = %s AND connector_revision_id = %s ORDER BY capability_key, capability_version",
            (tenant_id, revision_id),
        ).fetchall()
    return RevisionSnapshot(
        tenant_id=TenantId(tenant_id),
        revision_id=revision_id,
        connector_id=rev[0],
        requested_by=by[0],
        report_id=report_id,
        protocol=rev[1],
        lifecycle_state=rev[2],
        manifest=rev[3],
        config_hash=bytes(rev[4]),
        read_secret_ref=rev[5],
        write_secret_ref=rev[6],
        capabilities=[CapabilityRow(*c) for c in caps],
    )


def _dto(report: ValidationReport) -> ReportDTO:
    return ReportDTO(
        outcome=report.outcome,
        checks=[CheckDTO(c.name, c.passed, c.detail) for c in report.checks],
        not_tested=list(report.not_tested),
    )


def _health_event(checks: list[CheckDTO]) -> HealthEvent | None:
    by = {c.name: c.passed for c in checks}
    if by.get(CONNECTIVITY) is True and by.get(AUTHENTICATION) is True:
        return HealthEvent.PROBE_OK
    if by.get(CONNECTIVITY) is False or by.get(AUTHENTICATION) is False:
        return HealthEvent.PROBE_FAILED
    return None  # no probe was observed, health stays as it was


def _record_health(conn: Any, tenant_id: uuid.UUID, revision_id: uuid.UUID, checks: list[CheckDTO]) -> None:
    event = _health_event(checks)
    if event is None:
        return
    row = conn.execute(
        "SELECT health_state, circuit_state, consecutive_failures, consecutive_successes "
        "FROM connector_health WHERE tenant_id = %s AND connector_revision_id = %s FOR UPDATE",
        (tenant_id, revision_id),
    ).fetchone()
    state, circuit, fails, oks = (
        (HealthState(row[0]), row[1], row[2], row[3]) if row else (HealthState.UNKNOWN, "CLOSED", 0, 0)
    )
    ok = event is HealthEvent.PROBE_OK
    fails, oks = (0, oks + 1) if ok else (fails + 1, 0)
    try:
        state = next(iter(HEALTH_TABLE.resolve(state, event).targets))
    except InvalidTransition:
        pass  # for example healthy and another ok probe: the state is unchanged
    conn.execute(
        "INSERT INTO connector_health (tenant_id, connector_revision_id, health_state, circuit_state, "
        "consecutive_failures, consecutive_successes, last_probe_at, detail_code) "
        "VALUES (%s, %s, %s, %s, %s, %s, now(), %s) "
        "ON CONFLICT (tenant_id, connector_revision_id) DO UPDATE SET health_state = EXCLUDED.health_state, "
        "consecutive_failures = EXCLUDED.consecutive_failures, "
        "consecutive_successes = EXCLUDED.consecutive_successes, last_probe_at = now(), "
        "detail_code = EXCLUDED.detail_code, updated_at = now()",
        (tenant_id, revision_id, state.value, circuit, fails, oks, None if ok else "VALIDATION_PROBE_FAILED"),
    )


def finalize(conn: Any, inp: FinalizeInput) -> ValidationResult:
    tenant_id, report_id, revision_id = (
        uuid.UUID(inp.tenant_id),
        uuid.UUID(inp.report_id),
        uuid.UUID(inp.revision_id),
    )
    with tenant_transaction(conn, tenant_id):
        row = conn.execute(
            "SELECT outcome, config_hash FROM validation_reports WHERE tenant_id = %s AND id = %s FOR UPDATE",
            (tenant_id, report_id),
        ).fetchone()
        rev = conn.execute(
            "SELECT lifecycle_state, config_hash FROM connector_revisions "
            "WHERE tenant_id = %s AND id = %s FOR UPDATE",
            (tenant_id, revision_id),
        ).fetchone()
        if row is None or rev is None:
            raise ApplicationError(
                "validation report or revision not found", type="NOT_FOUND", non_retryable=True
            )
        state = ConnectorState(rev[0])
        if row[0] != "PENDING":  # replay of a completed finalize
            return ValidationResult(
                inp.report_id, inp.revision_id, row[0], state.value, state is ConnectorState.SHADOW_READY
            )
        checks = list(inp.report.checks)
        outcome = inp.report.outcome
        if bytes(rev[1]) != bytes(row[1]):  # the configuration changed while it was being validated
            checks.append(
                CheckDTO("config_unchanged", False, "the revision configuration changed during validation")
            )
            outcome = FAILED
        if state is not ConnectorState.VALIDATING:
            checks.append(CheckDTO("lifecycle_precondition", False, f"the revision is {state.value}"))
            outcome = FAILED
        report = ValidationReport(
            outcome, [ValidationCheck(c.name, c.passed, c.detail) for c in checks], inp.report.not_tested
        )
        _complete_report(
            conn, tenant_id, report_id, outcome, [asdict(c) for c in checks], list(inp.report.not_tested)
        )
        base = {"report_id": str(report_id), "revision_id": str(revision_id), "outcome": outcome}
        if state is ConnectorState.VALIDATING:
            _record_health(conn, tenant_id, revision_id, checks)
            if outcome == PASSED:
                state = _set_lifecycle(conn, tenant_id, revision_id, ConnectorEvent.VALIDATION_PASSED, state)
                _audit(
                    conn,
                    tenant_id,
                    "connector.validated",
                    None,
                    {**base, "not_tested": len(inp.report.not_tested)},
                )
                decision = shadow_ready_decision(report)
                if decision.ready:
                    state = _set_lifecycle(conn, tenant_id, revision_id, ConnectorEvent.SHADOW_READY, state)
                    _audit(conn, tenant_id, "connector.shadow_ready", None, base)
            else:
                state = _set_lifecycle(conn, tenant_id, revision_id, ConnectorEvent.VALIDATION_FAILED, state)
                _audit(
                    conn,
                    tenant_id,
                    "connector.validation_failed",
                    outcome,
                    {**base, "failed": [c.name for c in checks if not c.passed][:20]},
                )
        else:
            _audit(conn, tenant_id, "connector.validation_failed", "STATE_CONFLICT", base)
        return ValidationResult(
            inp.report_id, inp.revision_id, outcome, state.value, state is ConnectorState.SHADOW_READY
        )


class ValidationActivities:
    def __init__(self, dsn: str, targets: TargetFactory) -> None:
        self._dsn = dsn
        self._targets = targets

    def _connect(self) -> Any:
        return psycopg.connect(self._dsn)

    async def _db(self, fn: Callable[..., Any], *args: Any) -> Any:
        def run() -> Any:
            conn = self._connect()
            try:
                return fn(conn, *args)
            finally:
                conn.close()

        return await asyncio.to_thread(run)

    @activity.defn(name=PREPARE_ACTIVITY)
    async def prepare(self, inp: ValidationInput) -> PrepareResult:
        result: PrepareResult = await self._db(prepare, inp)
        return result

    @activity.defn(name=RUN_CHECKS_ACTIVITY)
    async def run_checks(self, inp: PrepareResult) -> ReportDTO:
        snapshot: RevisionSnapshot = await self._db(
            load_snapshot, uuid.UUID(inp.tenant_id), uuid.UUID(inp.revision_id), uuid.UUID(inp.report_id)
        )
        activity.heartbeat()
        try:
            target = await self._targets.build(snapshot)
        except CheckNotRun as exc:
            return ReportDTO(outcome=INCONCLUSIVE, not_tested=[f"target: {exc}"])
        report = await run_validation(target, snapshot)
        activity.heartbeat()
        return _dto(report)

    @activity.defn(name=FINALIZE_ACTIVITY)
    async def finalize(self, inp: FinalizeInput) -> ValidationResult:
        result: ValidationResult = await self._db(finalize, inp)
        return result


def validation_activity_functions(a: ValidationActivities) -> list[Callable[..., Any]]:
    return [a.prepare, a.run_checks, a.finalize]
