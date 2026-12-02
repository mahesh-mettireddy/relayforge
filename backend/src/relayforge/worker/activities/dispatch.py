"""Temporal activities of the governed executor (DSP-01, REC-07).

`dispatch.action` (the only activity that can send a write) is registered by `worker/registry.py` only
when the
ADR-22 gate is open (TASK-41, `forge.write_gate`). `dispatch.reconcile` and `dispatch.reconcile_request` read
and verify only, so they are always registered and are allowed in reconcile-only mode.

An activity is a thin shell. It carries identifiers and the expectations the workflow decided on, and
delegates to `DispatchExecutor`, which always loads the state by logical action ID first, so a duplicate
delivery, a retry after a worker crash and a replay all reach the same answer. Outcomes that are not final
raise a retryable error so Temporal retries later. An uncertain outcome is returned (never raised): it is
never retried blindly.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass

from temporalio import activity
from temporalio.exceptions import ApplicationError

from relayforge.application.dispatch import (
    ActionRef,
    DispatchExecutor,
    DispatchReport,
    DispatchStatus,
)
from relayforge.application.ports.types import ClaimExpectations
from relayforge.domain.errors import AuditUnavailable, DomainError

DISPATCH_ACTIVITY = "dispatch.action"
RECONCILE_ACTIVITY = "dispatch.reconcile"
RECONCILE_REQUEST_ACTIVITY = "dispatch.reconcile_request"
_RETRY_LATER = frozenset({DispatchStatus.IN_FLIGHT, DispatchStatus.RETRY_LATER})


@dataclass(frozen=True)
class DispatchInput:
    tenant_id: str
    run_id: str
    action_id: str
    action_hash: str  # hex
    dependency_vector_hash: str  # hex
    approval_id: str | None
    expected_control_revision: int


@dataclass(frozen=True)
class ReconcileRequestInput:
    """Started by the relay (START_RECONCILIATION). `reconciliation_id` names the operator request row when
    there is one (REC-03), `None` for an unprompted look-up."""

    tenant_id: str
    run_id: str
    action_id: str
    reconciliation_id: str | None = None


@dataclass(frozen=True)
class DispatchOutput:
    status: str
    reason_code: str | None
    attempt_no: int | None
    external_reference: str | None
    cancel_after_send: bool
    revoked_after_send: bool


def _ref(tenant_id: str, run_id: str, action_id: str) -> ActionRef:
    return ActionRef(uuid.UUID(tenant_id), uuid.UUID(run_id), uuid.UUID(action_id))


def _output(report: DispatchReport) -> DispatchOutput:
    return DispatchOutput(
        report.status.value,
        report.reason_code,
        report.attempt_no,
        report.external_reference,
        report.cancel_after_send,
        report.revoked_after_send,
    )


def _typed(exc: Exception) -> ApplicationError:
    """Typed errors keep their code. Audit unavailability is retryable (DSP-F03), refusals are not."""
    code = str(getattr(exc, "err_code", type(exc).__name__))
    return ApplicationError(str(exc), type=code, non_retryable=not isinstance(exc, AuditUnavailable))


class DispatchActivities:
    def __init__(self, executor: DispatchExecutor) -> None:
        self._executor = executor

    @activity.defn(name=DISPATCH_ACTIVITY)
    async def dispatch(self, inp: DispatchInput) -> DispatchOutput:
        expected = ClaimExpectations(
            bytes.fromhex(inp.action_hash),
            bytes.fromhex(inp.dependency_vector_hash),
            uuid.UUID(inp.approval_id) if inp.approval_id else None,
            inp.expected_control_revision,
        )
        try:
            report = await self._executor.dispatch(_ref(inp.tenant_id, inp.run_id, inp.action_id), expected)
        except DomainError as exc:
            raise _typed(exc) from exc
        if report.status in _RETRY_LATER:
            raise ApplicationError(
                f"dispatch not final: {report.status.value} {report.reason_code}",
                type=report.status.value,
                non_retryable=False,
            )
        return _output(report)

    @activity.defn(name=RECONCILE_ACTIVITY)
    async def reconcile(self, inp: DispatchInput) -> DispatchOutput:
        """Reads only. Allowed in reconcile-only mode."""
        try:
            report = await self._executor.reconcile(_ref(inp.tenant_id, inp.run_id, inp.action_id))
        except DomainError as exc:
            raise _typed(exc) from exc
        return _output(report)

    @activity.defn(name=RECONCILE_REQUEST_ACTIVITY)
    async def reconcile_request(self, inp: ReconcileRequestInput) -> DispatchOutput:
        """An operator request first (an attestation is applied or rejected, REC-03), then reads only: a
        lookup
        and an independent verification. It never sends a write and never retries one."""
        ref = _ref(inp.tenant_id, inp.run_id, inp.action_id)
        try:
            if inp.reconciliation_id is not None:
                resolved = await self._executor.apply_resolution(ref, uuid.UUID(inp.reconciliation_id))
                if resolved.state != "NOT_ATTESTATION":  # APPLIED or REJECTED: the request is settled
                    return DispatchOutput(
                        resolved.action_status or "UNKNOWN", resolved.reason_code or resolved.state,
                        None, None, False, False,
                    )  # fmt: skip
            report = await self._executor.reconcile(ref)
        except DomainError as exc:
            raise _typed(exc) from exc
        return _output(report)


def reconcile_activity_functions(a: DispatchActivities) -> list[Callable[..., object]]:
    """Read and verify only. Safe to register without the write capability."""
    return [a.reconcile, a.reconcile_request]


def dispatch_activity_functions(a: DispatchActivities) -> list[Callable[..., object]]:
    """Includes `dispatch.action`: register only behind the ADR-22 gate."""
    return [a.dispatch, *reconcile_activity_functions(a)]
