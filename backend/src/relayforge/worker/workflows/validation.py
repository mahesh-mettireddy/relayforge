"""Connector validation workflow (LLD STM-C-02..05, RF-01, RF-03). Workflow type name `ValidationWorkflow`.

Started by the outbox relay (kind START_VALIDATION). Deterministic: no database, clock, network or
random access.
All I/O is in the `validation.*` activities, called by name so this module imports nothing from
infrastructure or
Forge. Payloads are IDs, check names, short details and outcomes. No secret value and no row data.

prepare -> run_checks -> finalize. If the check activity fails past its retries the report is still completed
(INCONCLUSIVE, so the revision becomes FAILED and never SHADOW_READY) and never stays PENDING.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

PREPARE_ACTIVITY = "validation.prepare"
RUN_CHECKS_ACTIVITY = "validation.run_checks"
FINALIZE_ACTIVITY = "validation.finalize"


@dataclass
class ValidationInput:
    """The relay sends tenant_id, subject_type, subject_id (the connector revision) and ref_id (the
    report)."""

    tenant_id: str
    subject_type: str = "CONNECTOR_REVISION"
    subject_id: str = ""
    ref_id: str | None = None
    run_id: str | None = None
    command_id: str | None = None


@dataclass
class PrepareResult:
    tenant_id: str
    report_id: str
    revision_id: str
    done: bool  # the report was already completed (a replay), nothing left to do
    outcome: str
    lifecycle_state: str


@dataclass
class CheckDTO:
    name: str
    passed: bool
    detail: str = ""


@dataclass
class ReportDTO:
    outcome: str
    checks: list[CheckDTO] = field(default_factory=list)
    not_tested: list[str] = field(default_factory=list)


@dataclass
class FinalizeInput:
    tenant_id: str
    report_id: str
    revision_id: str
    report: ReportDTO


@dataclass
class ValidationResult:
    report_id: str
    revision_id: str
    outcome: str
    lifecycle_state: str
    shadow_ready: bool


_SHORT = timedelta(minutes=1)
_CHECKS = timedelta(minutes=5)
_RETRY = RetryPolicy(maximum_attempts=3, initial_interval=timedelta(seconds=1))
_NO_RETRY_ERRORS = ["NOT_FOUND"]


@workflow.defn(name="ValidationWorkflow")
class ValidationWorkflow:
    @workflow.run
    async def run(self, inp: ValidationInput) -> ValidationResult:
        prep: PrepareResult = await workflow.execute_activity(
            PREPARE_ACTIVITY,
            inp,
            result_type=PrepareResult,
            start_to_close_timeout=_SHORT,
            retry_policy=RetryPolicy(
                maximum_attempts=5,
                initial_interval=timedelta(seconds=1),
                non_retryable_error_types=_NO_RETRY_ERRORS,
            ),
        )
        if prep.done:
            return ValidationResult(
                prep.report_id,
                prep.revision_id,
                prep.outcome,
                prep.lifecycle_state,
                prep.lifecycle_state == "SHADOW_READY",
            )
        try:
            report: ReportDTO = await workflow.execute_activity(
                RUN_CHECKS_ACTIVITY,
                prep,
                result_type=ReportDTO,
                start_to_close_timeout=_CHECKS,
                heartbeat_timeout=timedelta(minutes=2),
                retry_policy=_RETRY,
            )
        except ActivityError:
            report = ReportDTO(
                outcome="INCONCLUSIVE",
                not_tested=["validation: the check activity failed after its retries, no check was observed"],
            )
        result: ValidationResult = await workflow.execute_activity(
            FINALIZE_ACTIVITY,
            FinalizeInput(prep.tenant_id, prep.report_id, prep.revision_id, report),
            result_type=ValidationResult,
            start_to_close_timeout=_SHORT,
            retry_policy=RetryPolicy(
                maximum_attempts=5,
                initial_interval=timedelta(seconds=1),
                non_retryable_error_types=_NO_RETRY_ERRORS,
            ),
        )
        return result


WORKFLOWS = [ValidationWorkflow]
