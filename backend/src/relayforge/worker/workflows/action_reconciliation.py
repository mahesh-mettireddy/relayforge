"""Post-close action reconciliation workflow (REC-02, REC-03, D-A18). Workflow type
`ActionReconciliationWorkflow`.

Started by the outbox relay (kind START_RECONCILIATION, subject ACTION) under a distinct workflow ID
`recon:<tenant>:<action_id>:<n>`, never under the closed run's ID. The relay sends `tenant_id`,
`subject_type`,
`subject_id` (the action), `run_id` and `ref_id` (the `reconciliations` row of an operator request, if any).

One activity does all of it: apply the operator request (an attestation) or look the effect up and verify it
independently. Both only read and update application state, and neither sends a write. This workflow never
dispatches and never retries a write. An action that stays unresolved ends as NEEDS_RECONCILIATION and waits
for the next sweep or request. Deterministic: no I/O here.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

ACTION_RECONCILIATION_WORKFLOW_TYPE = "ActionReconciliationWorkflow"
RECONCILE_REQUEST_ACTIVITY = "dispatch.reconcile_request"


@dataclass
class ActionReconciliationStart:
    tenant_id: str
    subject_type: str = "ACTION"
    subject_id: str = ""
    run_id: str | None = None
    ref_id: str | None = None
    command_id: str | None = None


@dataclass
class ReconcileRequestActivityInput:
    """Same fields as `worker.activities.dispatch.ReconcileRequestInput`."""

    tenant_id: str
    run_id: str
    action_id: str
    reconciliation_id: str | None = None


@dataclass
class ActivityOutcome:
    """Same fields as `worker.activities.dispatch.DispatchOutput`."""

    status: str
    reason_code: str | None
    attempt_no: int | None
    external_reference: str | None
    cancel_after_send: bool
    revoked_after_send: bool


@dataclass
class ActionReconciliationResult:
    action_id: str
    status: str
    reason_code: str | None


_TIMEOUT = timedelta(minutes=2)
_RETRY = RetryPolicy(maximum_attempts=5, initial_interval=timedelta(seconds=2), backoff_coefficient=2.0)


@workflow.defn(name=ACTION_RECONCILIATION_WORKFLOW_TYPE)
class ActionReconciliationWorkflow:
    @workflow.run
    async def run(self, inp: ActionReconciliationStart) -> ActionReconciliationResult:
        if inp.subject_type != "ACTION" or not inp.subject_id or not inp.run_id:
            raise ApplicationError(
                "a reconciliation start names an ACTION subject and its run",
                type="BAD_START",
                non_retryable=True,
            )
        try:
            out: ActivityOutcome = await workflow.execute_activity(
                RECONCILE_REQUEST_ACTIVITY,
                ReconcileRequestActivityInput(inp.tenant_id, inp.run_id, inp.subject_id, inp.ref_id),
                result_type=ActivityOutcome,
                start_to_close_timeout=_TIMEOUT,
                retry_policy=_RETRY,
            )
        except ActivityError as exc:
            raise ApplicationError(
                "the reconciliation did not finish", type="RECONCILIATION_FAILED", non_retryable=True
            ) from exc
        return ActionReconciliationResult(inp.subject_id, out.status, out.reason_code)


WORKFLOWS = [ActionReconciliationWorkflow]
