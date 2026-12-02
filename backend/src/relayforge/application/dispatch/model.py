"""Value types of the dispatch executor."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from uuid import UUID

from relayforge.application.ports.types import WriteCall


def derive_idempotency_key(tenant_id: UUID, logical_action_id: UUID) -> str:
    """The key sent to the target. A pure function of the stable logical action ID, so every attempt, every
    recovery path and every worker derive the same key (INV-13). 8 to 200 printable ASCII characters."""
    digest = hashlib.sha256(f"relayforge.idempotency.v1:{tenant_id}:{logical_action_id}".encode()).hexdigest()
    return f"rf1-{digest[:48]}"


@dataclass(frozen=True)
class ActionRef:
    tenant_id: UUID
    run_id: UUID
    action_id: UUID


@dataclass(frozen=True)
class FencedWriteCall(WriteCall):
    """WriteCall plus the expected resource revision (DSP-06). Adapters reading WriteCall only still work."""

    expected_resource_revision: str | None = None
    deadline_seconds: float | None = None


class ClaimStatus(StrEnum):
    CLAIMED = "CLAIMED"
    DENIED = "DENIED"  # authorization lost (STM-A-15): the action is DENIED, nothing is held
    RETRY_LATER = (
        "RETRY_LATER"  # lock timeout, deadlock, reservation held by another action: nothing consumed
    )
    RESOURCE_CONFLICT = "RESOURCE_CONFLICT"  # reservation QUARANTINED (DSP-12): nothing consumed
    NOT_DISPATCHABLE = (
        "NOT_DISPATCHABLE"  # run paused, cancelling, wrong revision (STM-X-03): nothing changes
    )
    ALREADY_CLAIMED = "ALREADY_CLAIMED"


class DispatchStatus(StrEnum):
    SUCCESS_REPORTED = "SUCCESS_REPORTED"  # sent, response says done, not yet verified
    DEFINITIVE_FAILURE = "DEFINITIVE_FAILURE"
    NOT_SENT = "NOT_SENT"
    ABORTED_PRE_SEND = "ABORTED_PRE_SEND"
    NEEDS_RECONCILIATION = "NEEDS_RECONCILIATION"  # uncertain outcome: never retried blindly
    IN_FLIGHT = "IN_FLIGHT"  # another delivery holds a live claim: no second send
    DENIED = "DENIED"
    RETRY_LATER = "RETRY_LATER"
    RESOURCE_CONFLICT = "RESOURCE_CONFLICT"
    NOT_DISPATCHABLE = "NOT_DISPATCHABLE"
    ALREADY_RESOLVED = "ALREADY_RESOLVED"
    VERIFIED_SUCCESS = "VERIFIED_SUCCESS"
    VERIFIED_NO_EFFECT = "VERIFIED_NO_EFFECT"


@dataclass(frozen=True)
class ActionState:
    """REC-07: what a dispatch-related activity loads first, by logical action ID."""

    action_status: str
    has_intent: bool
    dispatch_state: str | None
    attempt_no: int
    attempt_state: str | None
    receipt_state: str | None
    claim_expired: bool


@dataclass(frozen=True)
class IntentRecord:
    idempotency_key: str
    created: bool


@dataclass(frozen=True)
class ClaimGrant:
    attempt_id: UUID
    attempt_no: int
    fencing_generation: int
    claim_epoch: int
    idempotency_key: str
    capability_id: UUID
    capability_version: int
    external_fencing: str
    arguments: Mapping[str, Any]
    expected_resource_revision: str | None
    deadline_seconds: float
    policy_version: int = 0
    approval_id: UUID | None = None


@dataclass(frozen=True)
class ClaimDecision:
    status: ClaimStatus
    reason_code: str | None = None
    grant: ClaimGrant | None = None
    attempt_no: int | None = None


@dataclass(frozen=True)
class PreSendCheck:
    ok: bool
    reason_code: str | None = None


@dataclass(frozen=True)
class ResultRecord:
    """What `record_result` reports back: boundary events that arrived after the send are recorded."""

    attempt_no: int
    cancel_after_send: bool = False
    revoked_after_send: bool = False
    late: bool = False


@dataclass(frozen=True)
class DispatchReport:
    status: DispatchStatus
    reason_code: str | None = None
    attempt_no: int | None = None
    fencing_generation: int | None = None
    external_reference: str | None = None
    cancel_after_send: bool = False
    revoked_after_send: bool = False
    detail: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ReconcileTarget:
    """REC-02 inputs read from the capability descriptor and the intent."""

    idempotency_key: str
    reconcile_support: str
    absence_is_authoritative: bool
    verification_capability_id: UUID | None
    attempt_no: int


@dataclass(frozen=True)
class ResolutionResult:
    """REC-03: what applying an operator reconciliation request did. `applied` is False for a rejection."""

    applied: bool
    state: str  # APPLIED, REJECTED or NOT_ATTESTATION (VERIFY_NOW is a read, run `reconcile`)
    reason_code: str | None = None
    action_status: str | None = None
