"""Dispatch executor (DSP-01..15, REC-07, REC-W-08).

Order of one dispatch, each store call being its own short transaction:

1. load state by logical action ID and branch on it (REC-07). The adapter is only ever called from step 5.
2. record the intent and its audit event (DSP-02).
3. evaluate policy outside any transaction (the claim checks that the evaluated policy revision is current).
4. claim: authorization re-check, approval consume, reservation, fencing token, budget, attempt, audit
   (DSP-03).
5. pre-send recheck (DSP-05), then the adapter call with a deadline (DSP-06).
6. classify (DSP-07) and record receipt and audit in one transaction (DSP-08), then verify when a verifier
   exists.

An uncertain outcome (timeout, reset after send, cancellation, anything the adapter does not classify) is
recorded
as UNKNOWN and is never retried here. Exactly-once delivery is not claimed: the guarantee is "at most one
claim per logical action and one stable idempotency key", and a target without idempotency support keeps the
residual risk described in DSP-10.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from collections.abc import Awaitable, Callable
from uuid import UUID

from relayforge.application.dispatch.model import (
    ActionRef,
    ActionState,
    ClaimGrant,
    ClaimStatus,
    DispatchReport,
    DispatchStatus,
    FencedWriteCall,
    ResolutionResult,
)
from relayforge.application.dispatch.ports import DispatchStore
from relayforge.application.ports.adapters import ReconcilePort, WriteAdapter
from relayforge.application.ports.core import PolicyEvaluator
from relayforge.application.ports.transactional import Verifier
from relayforge.application.ports.types import (
    ClaimExpectations,
    DispatchOutcome,
    DispatchResult,
    ReconcileLookup,
    ReconcileOutcome,
    VerificationOutcome,
)
from relayforge.domain.errors import StateConflict
from relayforge.domain.ids import ActionId, CapabilityId, TenantContext, TenantId

BoundaryHook = Callable[[str], Awaitable[None]]
_RESOLVED = frozenset({"VERIFIED_SUCCESS", "VERIFIED_NO_EFFECT", "FAILED", "DENIED", "CANCELLED"})
_CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
_STATUS_OF_CLAIM = {
    ClaimStatus.DENIED: DispatchStatus.DENIED,
    ClaimStatus.RETRY_LATER: DispatchStatus.RETRY_LATER,
    ClaimStatus.RESOURCE_CONFLICT: DispatchStatus.RESOURCE_CONFLICT,
    ClaimStatus.NOT_DISPATCHABLE: DispatchStatus.NOT_DISPATCHABLE,
    ClaimStatus.ALREADY_CLAIMED: DispatchStatus.IN_FLIGHT,
}


def _code(value: object, default: str) -> str:
    return value if isinstance(value, str) and _CODE.match(value) else default


class DispatchExecutor:
    def __init__(
        self,
        store: DispatchStore,
        adapter: WriteAdapter,
        policy: PolicyEvaluator,
        *,
        worker_id: str,
        adapter_timeout: float = 10.0,
        claim_margin: float = 5.0,
        verifier: Verifier | None = None,
        reconciler: ReconcilePort | None = None,
        boundary: BoundaryHook | None = None,
    ) -> None:
        self._store = store
        self._adapter = adapter
        self._policy = policy
        self._worker_id = worker_id
        self._timeout = adapter_timeout
        self._margin = claim_margin
        self._verifier = verifier
        self._reconciler = reconciler
        self._boundary = boundary

    async def _at(self, name: str) -> None:
        if self._boundary is not None:
            await self._boundary(name)

    @staticmethod
    def _ctx(ref: ActionRef, request_id: str) -> TenantContext:
        return TenantContext(TenantId(ref.tenant_id), None, request_id)

    # ------------------------------------------------------------------ dispatch

    async def dispatch(self, ref: ActionRef, expected: ClaimExpectations) -> DispatchReport:
        state = await self._store.load_state(ref)
        early = await self._from_state(ref, state)
        if early is not None:
            return early
        await self._store.record_intent(ref)  # raises RecoveryModeActive, AuditUnavailable
        await self._at("after_intent")

        ctx = self._ctx(ref, f"dispatch:{ref.action_id}")
        request = await self._store.policy_request(ref)
        decision = await self._policy.evaluate(ctx, request)
        await self._at("after_policy")

        claim = await self._store.claim(
            ref, expected, decision, self._worker_id, self._timeout + self._margin
        )
        if claim.status is not ClaimStatus.CLAIMED or claim.grant is None:
            return DispatchReport(_STATUS_OF_CLAIM[claim.status], claim.reason_code, claim.attempt_no)
        grant = claim.grant
        await self._at("after_claim")

        check = await self._store.presend_check(ref, grant, self._worker_id)
        if check.ok:
            await self._at("before_send")  # cancellation or revocation may land here, DSP-14
            check = await self._store.presend_check(ref, grant, self._worker_id)
        if not check.ok:
            await self._store.abort_pre_send(ref, grant, check.reason_code or "PRE_SEND_CHECK_FAILED")
            return DispatchReport(
                DispatchStatus.ABORTED_PRE_SEND, check.reason_code, grant.attempt_no, grant.fencing_generation
            )

        call = FencedWriteCall(
            capability_id=CapabilityId(grant.capability_id),
            capability_version=grant.capability_version,
            arguments=grant.arguments,
            idempotency_key=grant.idempotency_key,
            fencing_generation=grant.fencing_generation if grant.external_fencing != "NONE" else None,
            expected_resource_revision=grant.expected_resource_revision,
            deadline_seconds=self._timeout,
        )
        result, reason = await self._send(ctx, ref, grant, call)
        await self._at("after_send")
        return await self._finish(ref, grant, result, reason)

    async def _send(
        self, ctx: TenantContext, ref: ActionRef, grant: ClaimGrant, call: FencedWriteCall
    ) -> tuple[DispatchResult | None, str]:
        """The only place the adapter is called. Returns (result, reason). None means UNKNOWN."""
        try:
            result = await asyncio.wait_for(self._adapter.dispatch(ctx, call), timeout=self._timeout)
        except TimeoutError:
            return None, "ADAPTER_TIMEOUT"
        except asyncio.CancelledError:
            # REC-W-08: cancelling the activity does not cancel the external request.
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await asyncio.shield(self._store.record_unknown(ref, grant, "ACTIVITY_CANCELLED"))
            raise
        except Exception as exc:  # the adapter contract classifies, anything else is UNKNOWN (DSP-07)
            return None, _code(type(exc).__name__.upper(), "ADAPTER_ERROR")
        if not isinstance(result, DispatchResult):
            return None, "ADAPTER_UNCLASSIFIED"
        return result, ""

    async def _finish(
        self, ref: ActionRef, grant: ClaimGrant, result: DispatchResult | None, reason: str
    ) -> DispatchReport:
        if result is None or result.outcome is DispatchOutcome.UNKNOWN:
            rec = await self._store.record_unknown(ref, grant, reason or "ADAPTER_UNKNOWN")
            return DispatchReport(
                DispatchStatus.NEEDS_RECONCILIATION,
                reason or "ADAPTER_UNKNOWN",
                grant.attempt_no,
                grant.fencing_generation,
                cancel_after_send=rec.cancel_after_send,
                revoked_after_send=rec.revoked_after_send,
            )
        receipt = result.receipt or {}
        rec = await self._store.record_result(
            ref,
            grant,
            result,
            retryable=receipt.get("retryable") is True,
            error_code=_code(receipt.get("error_code"), "ADAPTER_FAILURE"),
        )
        status = DispatchStatus(result.outcome.value)
        reference = receipt.get("external_reference")
        report = DispatchReport(
            status,
            None,
            grant.attempt_no,
            grant.fencing_generation,
            external_reference=reference if isinstance(reference, str) else None,
            cancel_after_send=rec.cancel_after_send,
            revoked_after_send=rec.revoked_after_send,
        )
        if status is DispatchStatus.SUCCESS_REPORTED:
            return await self._verify(ref, report)
        return report

    # ------------------------------------------------------------------ REC-07 branches

    async def _from_state(self, ref: ActionRef, state: ActionState) -> DispatchReport | None:
        if state.action_status in _RESOLVED:
            return DispatchReport(
                DispatchStatus.ALREADY_RESOLVED, state.action_status, state.attempt_no or None
            )
        if state.action_status == "OUTCOME_UNKNOWN":
            return DispatchReport(DispatchStatus.NEEDS_RECONCILIATION, "OUTCOME_UNKNOWN", state.attempt_no)
        if state.action_status == "DISPATCHING":
            if state.attempt_state == "CLAIMED":
                if not state.claim_expired:
                    return DispatchReport(DispatchStatus.IN_FLIGHT, "CLAIM_LIVE", state.attempt_no)
                await self._store.mark_claim_lost(ref)  # never re-sent from a recovery path
                return DispatchReport(
                    DispatchStatus.NEEDS_RECONCILIATION, "CLAIM_WITHOUT_RECEIPT", state.attempt_no
                )
            if state.attempt_state == "SUCCESS_REPORTED":
                report = DispatchReport(DispatchStatus.SUCCESS_REPORTED, "RECEIPT_RECORDED", state.attempt_no)
                return await self._verify(ref, report) if state.receipt_state == "PENDING" else report
            return DispatchReport(
                DispatchStatus.NEEDS_RECONCILIATION, "UNEXPECTED_ATTEMPT_STATE", state.attempt_no
            )
        if state.action_status in ("AUTHORIZED", "INTENT_RECORDED"):
            return None
        raise StateConflict(f"action is {state.action_status}, dispatch needs AUTHORIZED or INTENT_RECORDED")

    # ------------------------------------------------------------------ verification and reconciliation

    async def _verify(self, ref: ActionRef, report: DispatchReport) -> DispatchReport:
        if self._verifier is None:
            return report  # the receipt stays PENDING, verification runs later (REC-07)
        request = await self._store.verify_request(ref)
        if request is None:
            return report
        ctx = self._ctx(ref, f"verify:{ref.action_id}")
        try:
            result = await self._verifier.verify(ctx, request)
            outcome, evidence = result.outcome, dict(result.observed or {})
        except Exception:  # a verifier error is UNKNOWN, never success (DSP-08)
            outcome, evidence = VerificationOutcome.UNKNOWN, {"error": "VERIFIER_ERROR"}
        await self._store.record_verification(ref, outcome, evidence, request.verification_capability_id)
        if outcome is VerificationOutcome.VERIFIED_SUCCESS:
            return DispatchReport(
                DispatchStatus.VERIFIED_SUCCESS, None, report.attempt_no, report.fencing_generation,
                report.external_reference, report.cancel_after_send, report.revoked_after_send,
            )  # fmt: skip
        if outcome is VerificationOutcome.VERIFIED_NO_EFFECT:
            return DispatchReport(DispatchStatus.VERIFIED_NO_EFFECT, None, report.attempt_no)
        return DispatchReport(
            DispatchStatus.NEEDS_RECONCILIATION, "VERIFICATION_" + outcome.value, report.attempt_no
        )

    async def apply_resolution(self, ref: ActionRef, reconciliation_id: UUID) -> ResolutionResult:
        """REC-03. Database only: never calls the target, so it is allowed in reconcile-only mode."""
        return await self._store.apply_resolution(ref, reconciliation_id)

    async def reconcile(self, ref: ActionRef) -> DispatchReport:
        """REC-02. Reads only (lookup, verification). Allowed in reconcile-only mode, never sends a write."""
        state = await self._store.load_state(ref)
        if state.action_status in _RESOLVED:
            return DispatchReport(
                DispatchStatus.ALREADY_RESOLVED, state.action_status, state.attempt_no or None
            )
        if state.action_status == "DISPATCHING" and state.attempt_state == "CLAIMED":
            if not state.claim_expired:
                return DispatchReport(DispatchStatus.IN_FLIGHT, "CLAIM_LIVE", state.attempt_no)
            await self._store.mark_claim_lost(ref)
        elif state.action_status not in ("OUTCOME_UNKNOWN", "DISPATCHING"):
            raise StateConflict(f"action is {state.action_status}, nothing to reconcile")
        target = await self._store.reconcile_target(ref)
        if target.reconcile_support == "NONE" or self._reconciler is None:
            # REC-03: no trustworthy lookup. Stays unknown until an authorized resolution.
            return DispatchReport(
                DispatchStatus.NEEDS_RECONCILIATION, "NO_TRUSTWORTHY_LOOKUP", target.attempt_no
            )
        ctx = self._ctx(ref, f"reconcile:{ref.action_id}")
        found = await self._reconciler.lookup(
            ctx, ReconcileLookup(ActionId(ref.action_id), target.idempotency_key)
        )
        if found.outcome is ReconcileOutcome.FOUND:
            request = await self._store.verify_request(ref)
            if self._verifier is None or request is None:
                return DispatchReport(
                    DispatchStatus.NEEDS_RECONCILIATION, "NO_INDEPENDENT_VERIFIER", target.attempt_no
                )
            result = await self._verifier.verify(ctx, request)
            if result.outcome is VerificationOutcome.VERIFIED_SUCCESS:
                evidence = {**dict(found.evidence or {}), **dict(result.observed or {})}
                await self._store.record_reconciled(
                    ref, VerificationOutcome.VERIFIED_SUCCESS, evidence, request.verification_capability_id
                )
                return DispatchReport(DispatchStatus.VERIFIED_SUCCESS, None, target.attempt_no)
            return DispatchReport(
                DispatchStatus.NEEDS_RECONCILIATION, "VERIFICATION_" + result.outcome.value, target.attempt_no
            )
        if found.outcome is ReconcileOutcome.ABSENT and target.absence_is_authoritative:
            await self._store.record_reconciled(
                ref, VerificationOutcome.VERIFIED_NO_EFFECT, dict(found.evidence or {}),
                target.verification_capability_id,
            )  # fmt: skip
            return DispatchReport(DispatchStatus.VERIFIED_NO_EFFECT, None, target.attempt_no)
        return DispatchReport(DispatchStatus.NEEDS_RECONCILIATION, "LOOKUP_INCONCLUSIVE", target.attempt_no)
