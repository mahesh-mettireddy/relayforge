"""The store port of the dispatch executor. One method is one short transaction, none of them performs network
I/O (DSP-01). The PostgreSQL implementation lives in `relayforge.worker.activities.dispatch_db`."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol
from uuid import UUID

from relayforge.application.dispatch.model import (
    ActionRef,
    ActionState,
    ClaimDecision,
    ClaimGrant,
    IntentRecord,
    PreSendCheck,
    ReconcileTarget,
    ResolutionResult,
    ResultRecord,
)
from relayforge.application.ports.types import (
    ClaimExpectations,
    DispatchResult,
    PolicyDecision,
    PolicyRequest,
    VerificationOutcome,
    VerifyRequest,
)


class DispatchStore(Protocol):
    async def load_state(self, ref: ActionRef) -> ActionState:
        """REC-07: action, intent, latest attempt and receipt by logical action ID."""
        ...

    async def record_intent(self, ref: ActionRef) -> IntentRecord:
        """DSP-02. Idempotent. Audit failure aborts the transaction and raises AuditUnavailable."""
        ...

    async def policy_request(self, ref: ActionRef) -> PolicyRequest: ...

    async def claim(
        self,
        ref: ActionRef,
        expected: ClaimExpectations,
        policy: PolicyDecision,
        worker_id: str,
        deadline_seconds: float,
    ) -> ClaimDecision:
        """DSP-03 in one short transaction. Raises RecoveryModeActive or RecoveryModeUnavailable."""
        ...

    async def presend_check(self, ref: ActionRef, grant: ClaimGrant, worker_id: str) -> PreSendCheck:
        """DSP-05. Read only."""
        ...

    async def abort_pre_send(self, ref: ActionRef, grant: ClaimGrant, reason_code: str) -> None: ...

    async def record_result(
        self,
        ref: ActionRef,
        grant: ClaimGrant,
        result: DispatchResult,
        *,
        retryable: bool,
        error_code: str | None,
    ) -> ResultRecord:
        """DSP-08. Attempt state, receipt and audit commit together. Audit failure raises AuditUnavailable."""
        ...

    async def record_unknown(self, ref: ActionRef, grant: ClaimGrant, reason_code: str) -> ResultRecord:
        """STM-A-12 for an attempt of this worker."""
        ...

    async def mark_claim_lost(self, ref: ActionRef) -> None:
        """REC-07: a claim without receipt whose deadline passed becomes OUTCOME_UNKNOWN."""
        ...

    async def verify_request(self, ref: ActionRef) -> VerifyRequest | None: ...

    async def record_verification(
        self,
        ref: ActionRef,
        outcome: VerificationOutcome,
        evidence: Mapping[str, Any],
        verification_capability_id: UUID | None,
    ) -> None:
        """DSP-08 second half: sets the receipt verification state once and drives STM-A-13 or STM-A-12."""
        ...

    async def reconcile_target(self, ref: ActionRef) -> ReconcileTarget: ...

    async def record_reconciled(
        self,
        ref: ActionRef,
        outcome: VerificationOutcome,
        evidence: Mapping[str, Any],
        verification_capability_id: UUID | None,
    ) -> None:
        """STM-A-16 with `resolution_basis = VERIFIED`. Releases the reservation with the verified basis."""
        ...

    async def apply_resolution(self, ref: ActionRef, reconciliation_id: UUID) -> ResolutionResult:
        """REC-03: an independent attestation, by `reconciliations` row. Stored as MANUAL_ATTESTATION and
        never as a verified receipt. Rejections (self attestation, no evidence, wrong state) are recorded."""
        ...
