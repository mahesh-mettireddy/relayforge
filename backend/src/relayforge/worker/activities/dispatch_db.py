"""PostgreSQL `DispatchStore` (DSP-02, DSP-03, DSP-05, DSP-08, REC-07). Runs as rf_worker.

Every method is one short transaction with the tenant set first (A2-01). No method performs network I/O, so
no database lock is held while an adapter runs (DSP-01). Rows are locked in the DSP-04 order: run, action
proposal, intent, approval, reservation, budget. Anything that can wait for a lock sets a lock timeout, and a
lock timeout, deadlock or serialization failure returns RETRY_LATER and consumes nothing.

A guard failure rolls back the claim writes (savepoint) and then records the denial, so a denied claim holds
no reservation, no budget and no consumed approval (STM-A-15). The one state change that survives a refusal
is the approval's own EXPIRED or REVOKED record, which explains the refusal.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, TypeVar
from uuid import UUID, uuid4

import psycopg
from psycopg import errors as pgerr
from psycopg.types.json import Jsonb

from relayforge.application.dispatch.errors import RecoveryModeActive, RecoveryModeUnavailable
from relayforge.application.dispatch.model import (
    ActionRef,
    ActionState,
    ClaimDecision,
    ClaimGrant,
    ClaimStatus,
    IntentRecord,
    PreSendCheck,
    ReconcileTarget,
    ResolutionResult,
    ResultRecord,
    derive_idempotency_key,
)
from relayforge.application.ports.types import (
    ClaimExpectations,
    DispatchOutcome,
    DispatchResult,
    PolicyDecision,
    PolicyOutcome,
    PolicyRequest,
    VerificationOutcome,
    VerifyRequest,
)
from relayforge.domain.action import ACTION_TABLE, ActionEvent, ActionStatus
from relayforge.domain.errors import (
    ActivationRequired,
    ActivationStale,
    ApprovalExpired,
    ApprovalNotPending,
    ApprovalStale,
    AuditUnavailable,
    ModeForbidsWrite,
    NotFound,
    StateConflict,
)
from relayforge.domain.hashing import ActionHashDocument, BoundResource, action_hash
from relayforge.domain.ids import ActionId, CapabilityId
from relayforge.domain.run import RunEvent, RunStatus
from relayforge.domain.values import RunMode
from relayforge.infrastructure.activation import require_active_activation
from relayforge.infrastructure.db.tenant_context import tenant_transaction
from relayforge.infrastructure.dispatch.approval_consume import consume_approval, current_vector_hash
from relayforge.infrastructure.dispatch.recovery import assert_dispatch_allowed
from relayforge.worker.activities import run_db
from relayforge.worker.activities.run_db import Conn, RunRow

T = TypeVar("T")
BUDGET_KIND = "TOOL_CALLS"


def _budget_key(ref: Any) -> str:
    """One reservation per action: a replayed claim returns the same reservation and charges nothing twice."""
    return f"dispatch:{ref.action_id}"

LOCK_TIMEOUT = "2s"
LEASE_PADDING_SECONDS = 60.0
_RETRYABLE = (pgerr.LockNotAvailable, pgerr.DeadlockDetected, pgerr.SerializationFailure)
_EVIDENCE_LIMIT = 4096


class _Refused(Exception):
    """A guard failed after claim writes began. Rolls the savepoint back."""

    def __init__(self, status: ClaimStatus, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass(frozen=True)
class _Action:
    run_id: UUID
    status: str
    revision: int
    capability_id: UUID
    canonical_hash: bytes
    dependency_vector_hash: bytes
    resource_key: str
    expected_resource_revision: str | None
    arguments: Mapping[str, Any]
    classification: str
    effect_class: str
    risk_class: str


@dataclass(frozen=True)
class _Intent:
    id: UUID
    revision: int
    canonical_hash: bytes
    idempotency_key: str
    dispatch_state: str
    approval_id: UUID | None
    claim_generation: int | None
    claim_epoch: int | None
    claimed_by: str | None
    resources: tuple[tuple[UUID, int], ...]


def _evidence(value: Mapping[str, Any]) -> dict[str, Any]:
    raw = json.dumps(value, sort_keys=True, default=str)
    return (
        dict(value)
        if len(raw) <= _EVIDENCE_LIMIT
        else {"truncated": True, "sha256": hashlib.sha256(raw.encode()).hexdigest()}
    )


class PgDispatchStore:
    def __init__(
        self,
        dsn: str,
        *,
        clock: Callable[[], datetime] | None = None,
        lease_padding: float = LEASE_PADDING_SECONDS,
    ) -> None:
        self._dsn = dsn
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lease_padding = lease_padding

    async def _tx(self, tenant_id: UUID, work: Callable[[Conn], T]) -> T:
        def run() -> T:
            with psycopg.connect(self._dsn) as conn, tenant_transaction(conn, tenant_id):
                return work(conn)

        return await asyncio.to_thread(run)

    # ------------------------------------------------------------------ row loaders

    @staticmethod
    def _action(conn: Conn, ref: ActionRef, *, lock: bool = False) -> _Action:
        row = conn.execute(
            "SELECT run_id, status, revision, capability_id, canonical_hash, dependency_vector_hash, resource_key, "
            "expected_resource_revision, arguments, arguments_classification, effect_class, risk_class "
            "FROM action_proposals "
            "WHERE tenant_id = %s AND id = %s AND run_id = %s" + (" FOR UPDATE" if lock else ""),
            (ref.tenant_id, ref.action_id, ref.run_id),
        ).fetchone()
        if row is None:
            raise NotFound(
                "action not found"
            )  # RLS and the run predicate: another tenant's action is invisible
        return _Action(
            row[0],
            row[1],
            int(row[2]),
            row[3],
            bytes(row[4]),
            bytes(row[5]),
            row[6],
            row[7],
            row[8],
            row[9],
            row[10],
            row[11],
        )

    @staticmethod
    def _intent(conn: Conn, ref: ActionRef, *, lock: bool = False) -> _Intent | None:
        row = conn.execute(
            "SELECT id, revision, canonical_hash, idempotency_key, dispatch_state, approval_id, claim_generation, "
            "claim_epoch, claimed_by, expected_resource_state FROM action_intents "
            "WHERE tenant_id = %s AND action_id = %s" + (" FOR UPDATE" if lock else ""),
            (ref.tenant_id, ref.action_id),
        ).fetchone()
        if row is None:
            return None
        state = row[9] or {}
        resources = tuple(
            (UUID(r["entity_id"]), int(r["revision_no"])) for r in state.get("bound_resources", [])
        )
        return _Intent(
            row[0], int(row[1]), bytes(row[2]), row[3], row[4], row[5], row[6], row[7], row[8], resources
        )

    @staticmethod
    def _audit(
        conn: Conn,
        ref: ActionRef,
        event_type: str,
        reason: str | None,
        data: Mapping[str, Any],
        *,
        audit_id: UUID | None = None,
    ) -> UUID:
        """INV-19, DSP-15. Any failure to persist the audit event aborts the transaction and blocks the write."""
        eid = audit_id or uuid4()
        try:
            with conn.transaction():
                conn.execute(
                    "INSERT INTO audit_events (tenant_id, id, run_id, action_id, event_type, actor_kind, decision, "
                    "reason_code, data) VALUES (%s, %s, %s, %s, %s, 'SYSTEM', 'N_A', %s, %s)",
                    (ref.tenant_id, eid, ref.run_id, ref.action_id, event_type, reason, Jsonb(dict(data))),
                )
        except psycopg.Error as exc:
            raise AuditUnavailable(f"audit event {event_type} could not be persisted") from exc
        return eid

    @staticmethod
    def _action_to(
        conn: Conn, ref: ActionRef, a: _Action, event: ActionEvent, to: ActionStatus, basis: str | None = None
    ) -> None:
        ACTION_TABLE.resolve(ActionStatus(a.status), event, to)  # the domain table decides what is legal
        cur = conn.execute(
            "UPDATE action_proposals SET status = %s, resolution_basis = COALESCE(%s, resolution_basis), "
            "revision = revision + 1, updated_at = now() WHERE tenant_id = %s AND id = %s AND revision = %s",
            (to.value, basis, ref.tenant_id, ref.action_id, a.revision),
        )
        if cur.rowcount != 1:
            raise StateConflict("action changed concurrently")

    @staticmethod
    def _event(conn: Conn, ref: ActionRef, run: RunRow, event_type: str, data: Mapping[str, Any]) -> None:
        run_db.append_event(conn, ref.tenant_id, ref.run_id, run.control_revision, event_type, dict(data))

    # ------------------------------------------------------------------ REC-07

    async def load_state(self, ref: ActionRef) -> ActionState:
        def work(conn: Conn) -> ActionState:
            row = conn.execute(
                "SELECT p.status, i.id IS NOT NULL, i.dispatch_state, COALESCE(a.attempt_no, 0), a.state, r.verification_state, "
                "COALESCE(i.claim_deadline_at <= now(), false) "
                "FROM action_proposals p "
                "LEFT JOIN action_intents i ON i.tenant_id = p.tenant_id AND i.action_id = p.id "
                "LEFT JOIN LATERAL (SELECT id, attempt_no, state FROM action_attempts x WHERE x.tenant_id = p.tenant_id "
                "  AND x.action_id = p.id ORDER BY attempt_no DESC LIMIT 1) a ON true "
                "LEFT JOIN LATERAL (SELECT verification_state FROM receipts y WHERE y.tenant_id = p.tenant_id "
                "  AND y.attempt_id = a.id ORDER BY created_at DESC LIMIT 1) r ON true "
                "WHERE p.tenant_id = %s AND p.id = %s AND p.run_id = %s",
                (ref.tenant_id, ref.action_id, ref.run_id),
            ).fetchone()
            if row is None:
                raise NotFound("action not found")
            return ActionState(row[0], bool(row[1]), row[2], int(row[3]), row[4], row[5], bool(row[6]))

        return await self._tx(ref.tenant_id, work)

    # ------------------------------------------------------------------ DSP-02

    async def record_intent(self, ref: ActionRef) -> IntentRecord:
        def work(conn: Conn) -> IntentRecord:
            assert_dispatch_allowed(conn, ref.tenant_id)
            run = run_db.load_run(conn, ref.tenant_id, ref.run_id, lock=True)
            action = self._action(conn, ref, lock=True)
            existing = self._intent(conn, ref, lock=True)
            if existing is not None:
                return IntentRecord(existing.idempotency_key, False)
            if action.status != "AUTHORIZED":
                raise StateConflict(f"action is {action.status}, an intent needs AUTHORIZED")
            if run.mode is not RunMode.LIVE:
                raise ModeForbidsWrite("shadow and dry_run runs cannot record a write intent")
            if run.status is not RunStatus.EXECUTING or run.pause_requested or run.cancel_requested:
                raise StateConflict("run is not dispatchable")
            key = derive_idempotency_key(ref.tenant_id, ref.action_id)
            resources: list[dict[str, Any]] = []
            appr = conn.execute(
                "SELECT bound_resources FROM approvals WHERE tenant_id = %s AND action_id = %s AND status = 'APPROVED' "
                "ORDER BY created_at DESC LIMIT 1",
                (ref.tenant_id, ref.action_id),
            ).fetchone()
            if appr is not None:
                resources = list(appr[0])
            audit_id = self._audit(
                conn,
                ref,
                "action.intent",
                None,
                {"idempotency_key_sha256": hashlib.sha256(key.encode()).hexdigest()[:16]},
            )
            conn.execute(
                "INSERT INTO action_intents (tenant_id, id, action_id, canonical_hash, hash_version, "
                "expected_resource_state, idempotency_key, audit_event_id, dispatch_state) "
                "SELECT tenant_id, %s, id, canonical_hash, hash_version, %s, %s, %s, 'RECORDED' "
                "FROM action_proposals WHERE tenant_id = %s AND id = %s ON CONFLICT (tenant_id, action_id) DO NOTHING",
                (
                    uuid4(),
                    Jsonb({
                        "resource_key": action.resource_key,
                        "expected_resource_revision": action.expected_resource_revision,
                        "bound_resources": resources,
                    }),
                    key, audit_id, ref.tenant_id, ref.action_id,
                ),
            )  # fmt: skip
            self._action_to(conn, ref, action, ActionEvent.INTENT_PERSIST, ActionStatus.INTENT_RECORDED)
            self._event(conn, ref, run, "action.intent_recorded", {"action_id": str(ref.action_id)})
            return IntentRecord(key, True)

        return await self._tx(ref.tenant_id, work)

    async def policy_request(self, ref: ActionRef) -> PolicyRequest:
        def work(conn: Conn) -> PolicyRequest:
            run = run_db.load_run(conn, ref.tenant_id, ref.run_id)
            a = self._action(conn, ref)
            cap = conn.execute(
                "SELECT COALESCE(descriptor ->> 'destination', capability_key) FROM capabilities "
                "WHERE tenant_id = %s AND id = %s",
                (ref.tenant_id, a.capability_id),
            ).fetchone()
            if cap is None:
                raise NotFound("capability not found")
            from relayforge.domain.ids import RunId

            return PolicyRequest(
                run_id=RunId(ref.run_id),
                action_id=ActionId(ref.action_id),
                capability_id=CapabilityId(a.capability_id),
                action_hash=a.canonical_hash,
                mode=run.mode,
                data_class=a.classification.lower(),
                destination=str(cap[0]),
            )

        return await self._tx(ref.tenant_id, work)

    # ------------------------------------------------------------------ shared authorization guards

    def _guards(
        self, conn: Conn, ref: ActionRef, run: RunRow, a: _Action, intent: _Intent, policy_version: int
    ) -> str | None:
        """Authorization dependencies that DSP-03 reloads and DSP-05 re-evaluates. Returns a reason code."""
        t = ref.tenant_id
        tenant = conn.execute("SELECT status FROM tenants WHERE id = %s", (t,)).fetchone()
        if tenant is None or tenant[0] != "ACTIVE":
            return "TENANT_NOT_ACTIVE"
        if conn.execute(
            "SELECT 1 FROM run_capability_revocations WHERE tenant_id = %s AND run_id = %s AND capability_id = %s",
            (t, ref.run_id, a.capability_id),
        ).fetchone():
            return "CAPABILITY_REVOKED"
        conn_state = conn.execute(
            "SELECT cr.lifecycle_state FROM capabilities c JOIN connector_revisions cr "
            "ON cr.tenant_id = c.tenant_id AND cr.id = c.connector_revision_id WHERE c.tenant_id = %s AND c.id = %s",
            (t, a.capability_id),
        ).fetchone()
        if conn_state is None or conn_state[0] == "REVOKED":
            return "CONNECTOR_REVOKED"
        if not conn.execute(
            "SELECT 1 FROM activations a JOIN activation_capabilities ac ON ac.tenant_id = a.tenant_id "
            "AND ac.activation_id = a.id WHERE a.tenant_id = %s AND a.contract_revision_id = %s "
            "AND a.status = 'ACTIVE' AND a.expires_at > now() AND ac.capability_id = %s LIMIT 1",
            (t, self._contract_revision(conn, ref), a.capability_id),
        ).fetchone():
            return "ACTIVATION_NOT_EFFECTIVE"
        pol = conn.execute(
            "SELECT d.state, d.current_revision_no FROM runs r JOIN contract_revisions cr ON cr.tenant_id = r.tenant_id "
            "AND cr.id = r.contract_revision_id LEFT JOIN dependency_versions d ON d.tenant_id = cr.tenant_id "
            "AND d.dep_type = 'POLICY' AND d.dep_id = cr.policy_version_id WHERE r.tenant_id = %s AND r.id = %s",
            (t, ref.run_id),
        ).fetchone()
        if pol is None or pol[0] != "CURRENT" or int(pol[1]) != policy_version:
            return "POLICY_CHANGED"
        for entity_id, revision_no in intent.resources:
            e = conn.execute(
                "SELECT current_revision_no, tombstoned FROM entities WHERE tenant_id = %s AND id = %s",
                (t, entity_id),
            ).fetchone()
            if e is None or e[1] or int(e[0]) != revision_no:
                return "RESOURCE_CHANGED"
        return None

    @staticmethod
    def _recompute_hash(conn: Conn, ref: ActionRef, run: RunRow, a: _Action, intent: _Intent) -> bytes | None:
        """SEC-30: the canonical action hash rebuilt from the rows as they are now (DATA-HSH-01). The stored hash,
        the intent hash and the approved hash are all compared with this value, so a row changed after approval
        (arguments, resource key, capability version, connector configuration, mode) is detected."""
        row = conn.execute(
            "SELECT c.capability_version, c.connector_revision_id, cr.config_hash, cr.adapter_fingerprint, "
            "COALESCE(c.descriptor ->> 'destination', c.capability_key) FROM capabilities c "
            "JOIN connector_revisions cr ON cr.tenant_id = c.tenant_id AND cr.id = c.connector_revision_id "
            "WHERE c.tenant_id = %s AND c.id = %s",
            (ref.tenant_id, a.capability_id),
        ).fetchone()
        if row is None:
            return None
        doc = ActionHashDocument(
            tenant_id=ref.tenant_id,
            run_id=ref.run_id,
            capability_id=a.capability_id,
            capability_version=int(row[0]),
            connector_revision_id=row[1],
            connector_config_hash=bytes(row[2]).hex(),
            adapter_fingerprint=row[3],
            contract_revision_id=PgDispatchStore._contract_revision(conn, ref),
            mode=run.mode.value,
            effect_class=a.effect_class,
            risk_class=a.risk_class,
            destination=str(row[4]),
            resource_key=a.resource_key,
            expected_resource_revision=a.expected_resource_revision,
            bound_resources=[BoundResource(e, r) for e, r in intent.resources],
            arguments=a.arguments,
        )
        return action_hash(doc)

    @staticmethod
    def _contract_revision(conn: Conn, ref: ActionRef) -> UUID:
        row = conn.execute(
            "SELECT contract_revision_id FROM runs WHERE tenant_id = %s AND id = %s",
            (ref.tenant_id, ref.run_id),
        ).fetchone()
        return row[0]  # type: ignore[no-any-return]

    # ------------------------------------------------------------------ DSP-03

    async def claim(
        self,
        ref: ActionRef,
        expected: ClaimExpectations,
        policy: PolicyDecision,
        worker_id: str,
        deadline_seconds: float,
    ) -> ClaimDecision:
        def work(conn: Conn) -> ClaimDecision:
            conn.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")  # fixed constant, not input
            return self._claim(conn, ref, expected, policy, worker_id, deadline_seconds)

        try:
            return await self._tx(ref.tenant_id, work)
        except _RETRYABLE:
            return ClaimDecision(ClaimStatus.RETRY_LATER, "LOCK_CONTENTION")

    def _claim(
        self,
        conn: Conn,
        ref: ActionRef,
        exp: ClaimExpectations,
        policy: PolicyDecision,
        worker_id: str,
        deadline_seconds: float,
    ) -> ClaimDecision:
        t = ref.tenant_id
        assert_dispatch_allowed(conn, t)  # RF-B09, raises before any lock on business rows
        run = run_db.load_run(conn, t, ref.run_id, lock=True)  # DSP-04 order: run first
        a = self._action(conn, ref, lock=True)
        intent = self._intent(conn, ref, lock=True)
        if intent is None:
            raise StateConflict("no recorded intent for this action")
        attempt_no = self._last_attempt(conn, ref)
        if a.status == "DISPATCHING" or intent.dispatch_state == "CLAIMED":
            return ClaimDecision(ClaimStatus.ALREADY_CLAIMED, "ALREADY_CLAIMED", attempt_no=attempt_no)
        if a.status != "INTENT_RECORDED":
            raise StateConflict(f"action is {a.status}, a claim needs INTENT_RECORDED")

        # STM-X-03 and STM-G-06: the run must allow a new claim. Nothing changes when it does not.
        if run.mode is not RunMode.LIVE:
            return self._deny(conn, ref, run, a, "MODE_FORBIDS_WRITE")
        if run.cancel_requested:
            return ClaimDecision(ClaimStatus.NOT_DISPATCHABLE, "CANCEL_REQUESTED")
        if run.pause_requested:
            return ClaimDecision(ClaimStatus.NOT_DISPATCHABLE, "PAUSE_REQUESTED")
        if run.status is not RunStatus.EXECUTING:
            return ClaimDecision(ClaimStatus.NOT_DISPATCHABLE, "RUN_NOT_EXECUTING")
        if run.control_revision != exp.expected_control_revision:
            return ClaimDecision(ClaimStatus.NOT_DISPATCHABLE, "CONTROL_REVISION_CHANGED")

        # Exact binding: the action hash and the dependency vector the workflow decided on.
        if not (a.canonical_hash == exp.action_hash == intent.canonical_hash):
            return self._deny(conn, ref, run, a, "ACTION_HASH_MISMATCH")
        if self._recompute_hash(conn, ref, run, a, intent) != exp.action_hash:  # SEC-30
            return self._deny(conn, ref, run, a, "ACTION_HASH_RECOMPUTE_MISMATCH")
        if a.dependency_vector_hash != exp.dependency_vector_hash:
            return self._deny(conn, ref, run, a, "DEPENDENCY_VECTOR_MISMATCH")

        # Policy decision, evaluated by the caller outside any transaction, must still be current (DSP-03 (1)).
        if policy.outcome is PolicyOutcome.DENY:
            return self._deny(conn, ref, run, a, "POLICY_DENIED")
        if policy.outcome is PolicyOutcome.APPROVAL_REQUIRED and exp.approval_id is None:
            return self._deny(conn, ref, run, a, "APPROVAL_REQUIRED")
        reason = self._guards(conn, ref, run, a, intent, policy.policy_version)
        if reason is not None:
            return self._deny(conn, ref, run, a, reason)
        if exp.approval_id is not None and intent.approval_id not in (None, exp.approval_id):
            return self._deny(conn, ref, run, a, "APPROVAL_MISMATCH")

        refused: _Refused | None = None
        denial: str | None = None
        grant: ClaimGrant | None = None
        try:
            with conn.transaction():  # savepoint: a refusal rolls back everything below
                if exp.approval_id is not None:
                    outcome = self._consume(conn, ref, exp, a)
                    if outcome is not None:
                        denial = outcome  # the approval's own EXPIRED/REVOKED record stays
                if denial is None:
                    # INV-15, EVAL-25: the live activation is re-derived from authoritative rows inside this claim
                    # transaction. Its FOR SHARE lock makes a concurrent revoke wait for this claim: a revoke before
                    # the claim refuses it (and rolls the consumption back), a revoke after it leaves the claimed
                    # action to the pre-send checks. The activation's epoch is recorded as claim_epoch.
                    epoch = self._require_activation(conn, ref, run)
                    grant = self._acquire(
                        conn, ref, run, a, intent, exp, policy, worker_id, deadline_seconds, epoch
                    )
        except _Refused as r:
            refused = r
        if denial is not None:
            return self._deny(conn, ref, run, a, denial)
        if refused is not None:
            if refused.status is ClaimStatus.DENIED:
                return self._deny(conn, ref, run, a, refused.reason)
            return ClaimDecision(refused.status, refused.reason)
        if grant is None:
            raise StateConflict("claim produced no grant")
        return ClaimDecision(ClaimStatus.CLAIMED, None, grant, grant.attempt_no)

    def _require_activation(self, conn: Conn, ref: ActionRef, run: RunRow) -> int:
        try:
            active = require_active_activation(conn, ref.tenant_id, self._contract_revision(conn, ref), run.mode.value)
        except ActivationRequired as exc:
            raise _Refused(ClaimStatus.DENIED, "ACTIVATION_REQUIRED") from exc
        except ActivationStale as exc:
            raise _Refused(ClaimStatus.DENIED, "ACTIVATION_STALE") from exc
        if active is None:  # live mode always yields an activation, so this is a defect: fail closed
            raise _Refused(ClaimStatus.DENIED, "ACTIVATION_REQUIRED")
        return active.revocation_epoch

    @staticmethod
    def _last_attempt(conn: Conn, ref: ActionRef) -> int:
        row = conn.execute(
            "SELECT COALESCE(max(attempt_no), 0) FROM action_attempts WHERE tenant_id = %s AND action_id = %s",
            (ref.tenant_id, ref.action_id),
        ).fetchone()
        return int(row[0])

    def _consume(self, conn: Conn, ref: ActionRef, exp: ClaimExpectations, a: _Action) -> str | None:
        """STM-P-06, DSP-11. Returns a denial reason, or None when the approval is consumed or reused."""
        if exp.approval_id is None:
            return "APPROVAL_REQUIRED"
        checked = conn.execute(  # maker/checker (STM-P-02): an APPROVE by a principal other than the maker
            "SELECT 1 FROM approval_decisions d JOIN approvals a ON a.tenant_id = d.tenant_id AND a.id = d.approval_id "
            "WHERE d.tenant_id = %s AND d.approval_id = %s AND d.decision = 'APPROVE' "
            "AND d.actor_principal_id IS NOT NULL AND d.actor_principal_id <> a.maker_principal_id LIMIT 1",
            (ref.tenant_id, exp.approval_id),
        ).fetchone()
        if checked is None:
            return "APPROVAL_NOT_CHECKED"
        try:
            out = consume_approval(
                conn, ref.tenant_id, exp.approval_id, ref.action_id, exp.action_hash, self._clock()
            )
        except NotFound:
            return "APPROVAL_NOT_FOUND"
        if out.error is None:
            return None
        if isinstance(out.error, ApprovalExpired):
            return "APPROVAL_EXPIRED"
        if isinstance(out.error, ApprovalNotPending):
            return "APPROVAL_NOT_PENDING"
        if isinstance(out.error, ApprovalStale):
            return "APPROVAL_STALE"
        return "APPROVAL_UNUSABLE"

    def _acquire(
        self,
        conn: Conn,
        ref: ActionRef,
        run: RunRow,
        a: _Action,
        intent: _Intent,
        exp: ClaimExpectations,
        policy: PolicyDecision,
        worker_id: str,
        deadline_seconds: float,
        epoch: int,
    ) -> ClaimGrant:
        t = ref.tenant_id
        lease = deadline_seconds + self._lease_padding
        rsv = conn.execute(
            "SELECT id, generation, state, holder_action_id, revision FROM resource_reservations "
            "WHERE tenant_id = %s AND resource_key = %s FOR UPDATE",
            (t, a.resource_key),
        ).fetchone()
        if rsv is None:
            conn.execute(
                "INSERT INTO resource_reservations (tenant_id, id, resource_key, generation, state, holder_run_id, "
                "holder_action_id, lease_expires_at) VALUES (%s, %s, %s, 1, 'HELD', %s, %s, now() + make_interval(secs => %s)) "
                "ON CONFLICT (tenant_id, resource_key) DO NOTHING",
                (t, uuid4(), a.resource_key, ref.run_id, ref.action_id, lease),
            )
            rsv = conn.execute(
                "SELECT id, generation, state, holder_action_id, revision FROM resource_reservations "
                "WHERE tenant_id = %s AND resource_key = %s FOR UPDATE",
                (t, a.resource_key),
            ).fetchone()
            if rsv is None or rsv[3] != ref.action_id or int(rsv[1]) != 1 or rsv[4] != 1:
                raise _Refused(ClaimStatus.RETRY_LATER, "RESOURCE_HELD")
            reservation_id, generation = rsv[0], 1
        else:
            reservation_id, generation, state, holder, revision = (
                rsv[0],
                int(rsv[1]) + 1,
                rsv[2],
                rsv[3],
                rsv[4],
            )
            if state == "QUARANTINED":
                raise _Refused(ClaimStatus.RESOURCE_CONFLICT, "RESOURCE_QUARANTINED")  # DSP-12
            if state == "HELD" and holder != ref.action_id:
                raise _Refused(
                    ClaimStatus.RETRY_LATER, "RESOURCE_HELD"
                )  # lease expiry never frees it (A2-10)
            cur = conn.execute(
                "UPDATE resource_reservations SET generation = %s, state = 'HELD', holder_run_id = %s, "
                "holder_action_id = %s, lease_expires_at = now() + make_interval(secs => %s), released_basis = NULL, "
                "quarantine_reason = NULL, revision = revision + 1, updated_at = now() "
                "WHERE tenant_id = %s AND id = %s AND revision = %s",
                (generation, ref.run_id, ref.action_id, lease, t, reservation_id, revision),
            )
            if cur.rowcount != 1:
                raise _Refused(ClaimStatus.RETRY_LATER, "RESERVATION_CHANGED")
        if not run_db.reserve_budget(conn, t, ref.run_id, BUDGET_KIND, 1, _budget_key(ref)):
            raise _Refused(ClaimStatus.DENIED, "BUDGET_EXHAUSTED")

        attempt_no = self._last_attempt(conn, ref) + 1
        attempt_id = uuid4()
        conn.execute(
            "INSERT INTO action_attempts (tenant_id, id, action_id, attempt_no, state, claim_generation, approval_id, "
            "started_at, worker_identity) VALUES (%s, %s, %s, %s, 'CLAIMED', %s, %s, now(), %s)",
            (t, attempt_id, ref.action_id, attempt_no, generation, exp.approval_id, worker_id),
        )
        cur = conn.execute(
            "UPDATE action_intents SET dispatch_state = 'CLAIMED', approval_id = %s, reservation_id = %s, "
            "claim_generation = %s, claim_epoch = %s, claim_deadline_at = now() + make_interval(secs => %s), "
            "claimed_by = %s, claimed_at = now(), revision = revision + 1, updated_at = now() "
            "WHERE tenant_id = %s AND id = %s AND revision = %s",
            (
                exp.approval_id,
                reservation_id,
                generation,
                epoch,
                deadline_seconds,
                worker_id,
                t,
                intent.id,
                intent.revision,
            ),
        )
        if cur.rowcount != 1:
            raise _Refused(ClaimStatus.RETRY_LATER, "INTENT_CHANGED")
        self._action_to(conn, ref, a, ActionEvent.DISPATCH_CLAIMED, ActionStatus.DISPATCHING)
        self._audit(
            conn, ref, "action.claimed", None,
            {"attempt_no": attempt_no, "fencing_generation": generation, "claim_epoch": epoch, "worker": worker_id,
             "policy_version": policy.policy_version},
        )  # fmt: skip
        self._event(
            conn, ref, run, "attempt.started", {"attempt_no": attempt_no, "fencing_generation": generation}
        )
        cap = conn.execute(
            "SELECT capability_version, external_fencing FROM capabilities WHERE tenant_id = %s AND id = %s",
            (t, a.capability_id),
        ).fetchone()
        return ClaimGrant(
            attempt_id=attempt_id, attempt_no=attempt_no, fencing_generation=generation, claim_epoch=epoch,
            idempotency_key=intent.idempotency_key, capability_id=a.capability_id, capability_version=int(cap[0]),
            external_fencing=cap[1], arguments=a.arguments, expected_resource_revision=a.expected_resource_revision,
            deadline_seconds=deadline_seconds, policy_version=policy.policy_version, approval_id=exp.approval_id,
        )  # fmt: skip

    def _deny(self, conn: Conn, ref: ActionRef, run: RunRow, a: _Action, reason: str) -> ClaimDecision:
        """STM-A-15: authorization lost before the claim. No reservation or budget is held."""
        self._action_to(conn, ref, a, ActionEvent.AUTHORIZATION_LOST_PRE_CLAIM, ActionStatus.DENIED)
        self._audit(conn, ref, "action.denied", reason, {"stage": "claim"})
        self._event(conn, ref, run, "action.denied", {"reason_code": reason})
        return ClaimDecision(ClaimStatus.DENIED, reason)

    # ------------------------------------------------------------------ DSP-05

    async def presend_check(self, ref: ActionRef, grant: ClaimGrant, worker_id: str) -> PreSendCheck:
        def work(conn: Conn) -> PreSendCheck:
            try:
                assert_dispatch_allowed(conn, ref.tenant_id)
            except RecoveryModeActive:
                return PreSendCheck(False, "RECOVERY_MODE_ACTIVE")
            except RecoveryModeUnavailable:
                return PreSendCheck(False, "RECOVERY_MODE_UNAVAILABLE")
            run = run_db.load_run(conn, ref.tenant_id, ref.run_id)
            a = self._action(conn, ref)
            intent = self._intent(conn, ref)
            if intent is None or intent.dispatch_state != "CLAIMED" or a.status != "DISPATCHING":
                return PreSendCheck(False, "CLAIM_NOT_HELD")
            if intent.claimed_by != worker_id or intent.claim_generation != grant.fencing_generation:
                return PreSendCheck(False, "CLAIM_SUPERSEDED")
            at = conn.execute(
                "SELECT state, claim_deadline_at > now() FROM action_attempts a JOIN action_intents i "
                "ON i.tenant_id = a.tenant_id AND i.action_id = a.action_id WHERE a.tenant_id = %s AND a.id = %s",
                (ref.tenant_id, grant.attempt_id),
            ).fetchone()
            if at is None or at[0] != "CLAIMED":
                return PreSendCheck(False, "CLAIM_SUPERSEDED")
            if not at[1]:
                return PreSendCheck(False, "CLAIM_DEADLINE_PASSED")
            rsv = conn.execute(
                "SELECT generation, state, holder_action_id FROM resource_reservations "
                "WHERE tenant_id = %s AND resource_key = %s",
                (ref.tenant_id, a.resource_key),
            ).fetchone()
            if (
                rsv is None
                or int(rsv[0]) != grant.fencing_generation
                or rsv[1] != "HELD"
                or rsv[2] != ref.action_id
            ):
                return PreSendCheck(False, "FENCED")  # DSP-10: a superseded claim never sends
            if run.cancel_requested:
                return PreSendCheck(False, "CANCEL_REQUESTED")
            # Full re-evaluation, not only an epoch comparison (DSP-05).
            reason = self._guards(conn, ref, run, a, intent, grant.policy_version)
            if reason is not None:
                return PreSendCheck(False, reason)
            if grant.approval_id is not None and not self._approval_effective(conn, ref, grant.approval_id):
                return PreSendCheck(False, "APPROVAL_NOT_EFFECTIVE")
            if (
                not (a.canonical_hash == intent.canonical_hash)
                or self._recompute_hash(conn, ref, run, a, intent) != a.canonical_hash
            ):
                return PreSendCheck(False, "ACTION_HASH_MISMATCH")
            return PreSendCheck(True)

        return await self._tx(ref.tenant_id, work)

    def _approval_effective(self, conn: Conn, ref: ActionRef, approval_id: UUID) -> bool:
        from relayforge.infrastructure.dispatch.approval_consume import _load

        try:
            loaded = _load(conn, ref.tenant_id, approval_id, lock=False)
        except NotFound:
            return False
        ap = loaded.approval
        if ap.status.value != "CONSUMED" or ap.consumed_logical_action_id != ref.action_id:
            return False
        eff = ap.effective_status(self._clock(), current_vector_hash(conn, ref.tenant_id, loaded))
        return eff.value == "CONSUMED"

    # ------------------------------------------------------------------ attempt endings

    def _owned_attempt(
        self, conn: Conn, ref: ActionRef, grant: ClaimGrant
    ) -> tuple[_Action, _Intent, str | None]:
        """Locks run, action, intent and attempt. Returns the attempt state ('CLAIMED' means this worker still owns it)."""
        a = self._action(conn, ref, lock=True)
        intent = self._intent(conn, ref, lock=True)
        if intent is None:
            raise StateConflict("no recorded intent for this action")
        att = conn.execute(
            "SELECT state FROM action_attempts WHERE tenant_id = %s AND id = %s FOR UPDATE",
            (ref.tenant_id, grant.attempt_id),
        ).fetchone()
        owns = (
            att is not None and att[0] == "CLAIMED" and intent.dispatch_state == "CLAIMED"
            and intent.claim_generation == grant.fencing_generation
        )  # fmt: skip
        return a, intent, ("CLAIMED" if owns else (att[0] if att else None))

    def _release(
        self,
        conn: Conn,
        ref: ActionRef,
        a: _Action,
        intent: _Intent,
        generation: int,
        basis: str,
        *,
        clear_claim: bool = True,
    ) -> None:
        conn.execute(
            "UPDATE resource_reservations SET state = 'RELEASED', released_basis = %s, holder_run_id = NULL, "
            "holder_action_id = NULL, lease_expires_at = NULL, quarantine_reason = NULL, revision = revision + 1, "
            "updated_at = now() WHERE tenant_id = %s AND resource_key = %s AND generation = %s AND holder_action_id = %s",
            (basis, ref.tenant_id, a.resource_key, generation, ref.action_id),
        )
        if clear_claim:
            conn.execute(
                "UPDATE action_intents SET dispatch_state = 'RELEASED', claim_generation = NULL, claim_epoch = NULL, "
                "claim_deadline_at = NULL, claimed_by = NULL, revision = revision + 1, updated_at = now() "
                "WHERE tenant_id = %s AND id = %s",
                (ref.tenant_id, intent.id),
            )

    async def abort_pre_send(self, ref: ActionRef, grant: ClaimGrant, reason_code: str) -> None:
        def work(conn: Conn) -> None:
            run = run_db.load_run(conn, ref.tenant_id, ref.run_id, lock=True)
            a, intent, state = self._owned_attempt(conn, ref, grant)
            if state != "CLAIMED":
                return  # not this worker's claim any more: it changes nothing
            conn.execute(
                "UPDATE action_attempts SET state = 'ABORTED_PRE_SEND', finished_at = now(), error_code = %s, "
                "retryable = true, revision = revision + 1, updated_at = now() WHERE tenant_id = %s AND id = %s",
                (reason_code[:64], ref.tenant_id, grant.attempt_id),
            )
            self._release(conn, ref, a, intent, grant.fencing_generation, "KNOWN_NOT_SENT")
            self._action_to(conn, ref, a, ActionEvent.DEFINITIVE_FAILURE, ActionStatus.INTENT_RECORDED)
            run_db.settle_budget(conn, ref.tenant_id, ref.run_id, BUDGET_KIND, _budget_key(ref), 0)
            self._audit(conn, ref, "action.aborted_pre_send", reason_code, {"attempt_no": grant.attempt_no})
            self._event(
                conn,
                ref,
                run,
                "attempt.aborted_pre_send",
                {"attempt_no": grant.attempt_no, "reason_code": reason_code},
            )

        await self._tx(ref.tenant_id, work)

    def _after_send_flags(
        self, conn: Conn, ref: ActionRef, a: _Action, run: RunRow, grant: ClaimGrant
    ) -> tuple[bool, bool]:
        revoked = (
            conn.execute(
                "SELECT 1 FROM run_capability_revocations WHERE tenant_id = %s AND run_id = %s AND capability_id = %s",
                (ref.tenant_id, ref.run_id, a.capability_id),
            ).fetchone()
            is not None
        )
        if not revoked and grant.approval_id is not None:
            revoked = not self._approval_effective(conn, ref, grant.approval_id)
        return run.cancel_requested, revoked

    def _record_boundary(
        self, conn: Conn, ref: ActionRef, run: RunRow, grant: ClaimGrant, cancel: bool, revoked: bool
    ) -> None:
        """DSP-14: a cancel or revocation that arrives after the send is recorded. The effect is verified, not rolled back."""
        for flag, kind in ((cancel, "action.cancel_after_send"), (revoked, "action.revoked_after_send")):
            if flag:
                self._audit(conn, ref, kind, None, {"attempt_no": grant.attempt_no})
                self._event(conn, ref, run, kind, {"attempt_no": grant.attempt_no})

    async def record_result(
        self,
        ref: ActionRef,
        grant: ClaimGrant,
        result: DispatchResult,
        *,
        retryable: bool,
        error_code: str | None,
    ) -> ResultRecord:
        receipt = result.receipt or {}
        digest = hashlib.sha256(json.dumps(receipt, sort_keys=True, default=str).encode()).digest()
        ext = receipt.get("external_reference")
        external = ext[:200] if isinstance(ext, str) else None

        def work(conn: Conn) -> ResultRecord:
            run = run_db.load_run(conn, ref.tenant_id, ref.run_id, lock=True)
            a, intent, state = self._owned_attempt(conn, ref, grant)
            cancel, revoked = self._after_send_flags(conn, ref, a, run, grant)
            if state != "CLAIMED":
                # Fenced or already marked unknown by recovery: keep the evidence, change no state.
                self._audit(
                    conn, ref, "action.late_result", result.outcome.value, {"attempt_no": grant.attempt_no}
                )
                if result.outcome is DispatchOutcome.SUCCESS_REPORTED:
                    self._receipt(conn, ref, grant, "PENDING", external, digest, None, None)
                return ResultRecord(grant.attempt_no, cancel, revoked, late=True)
            outcome = result.outcome
            if outcome is DispatchOutcome.SUCCESS_REPORTED:
                conn.execute(
                    "UPDATE action_attempts SET state = 'SUCCESS_REPORTED', finished_at = now(), external_reference = %s, "
                    "revision = revision + 1, updated_at = now() WHERE tenant_id = %s AND id = %s",
                    (external, ref.tenant_id, grant.attempt_id),
                )
                self._receipt(conn, ref, grant, "PENDING", external, digest, None, None)
                run_db.settle_budget(conn, ref.tenant_id, ref.run_id, BUDGET_KIND, _budget_key(ref), 1)
                if run.status is RunStatus.EXECUTING:  # STM-R-16
                    run_db.transition(
                        conn,
                        run,
                        RunEvent.ADAPTER_RESULT,
                        key=f"dispatch:{ref.action_id}:{grant.attempt_no}:result",
                    )
            elif outcome is DispatchOutcome.DEFINITIVE_FAILURE:
                conn.execute(
                    "UPDATE action_attempts SET state = 'FAILED_DEFINITIVE', finished_at = now(), error_code = %s, "
                    "retryable = %s, revision = revision + 1, updated_at = now() WHERE tenant_id = %s AND id = %s",
                    (error_code, retryable, ref.tenant_id, grant.attempt_id),
                )
                self._receipt(conn, ref, grant, "VERIFIED_NO_EFFECT", None, digest, None,
                              {"basis": "ADAPTER_DEFINITIVE_FAILURE", "error_code": error_code})  # fmt: skip
                self._release(conn, ref, a, intent, grant.fencing_generation, "VERIFIED_NO_EFFECT")
                if retryable:
                    self._action_to(
                        conn, ref, a, ActionEvent.DEFINITIVE_FAILURE, ActionStatus.INTENT_RECORDED
                    )
                else:
                    self._action_to(
                        conn, ref, a, ActionEvent.DEFINITIVE_FAILURE, ActionStatus.FAILED, "VERIFIED"
                    )
                run_db.settle_budget(conn, ref.tenant_id, ref.run_id, BUDGET_KIND, _budget_key(ref), 1)
            elif outcome is DispatchOutcome.NOT_SENT:
                conn.execute(
                    "UPDATE action_attempts SET state = 'NOT_SENT', finished_at = now(), error_code = %s, retryable = true, "
                    "revision = revision + 1, updated_at = now() WHERE tenant_id = %s AND id = %s",
                    (error_code, ref.tenant_id, grant.attempt_id),
                )
                self._release(conn, ref, a, intent, grant.fencing_generation, "KNOWN_NOT_SENT")
                self._action_to(conn, ref, a, ActionEvent.DEFINITIVE_FAILURE, ActionStatus.INTENT_RECORDED)
                run_db.settle_budget(conn, ref.tenant_id, ref.run_id, BUDGET_KIND, _budget_key(ref), 0)
            else:
                raise StateConflict("UNKNOWN is recorded with record_unknown")
            self._audit(
                conn,
                ref,
                "action.result",
                outcome.value,
                {
                    "attempt_no": grant.attempt_no,
                    "error_code": error_code if outcome is not DispatchOutcome.SUCCESS_REPORTED else None,
                },
            )
            self._event(
                conn, ref, run, "attempt.finished", {"attempt_no": grant.attempt_no, "outcome": outcome.value}
            )
            self._record_boundary(conn, ref, run, grant, cancel, revoked)
            return ResultRecord(grant.attempt_no, cancel, revoked)

        return await self._tx(ref.tenant_id, work)

    @staticmethod
    def _receipt(
        conn: Conn,
        ref: ActionRef,
        grant: ClaimGrant | None,
        state: str,
        external: str | None,
        digest: bytes | None,
        capability: UUID | None,
        evidence: Mapping[str, Any] | None,
        attempt_id: UUID | None = None,
    ) -> UUID:
        rid = uuid4()
        conn.execute(
            "INSERT INTO receipts (tenant_id, id, action_id, attempt_id, external_reference, response_digest, "
            "verification_state, verification_capability_id, verification_evidence, verified_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, CASE WHEN %s = 'PENDING' THEN NULL ELSE now() END)",
            (ref.tenant_id, rid, ref.action_id, attempt_id or (grant.attempt_id if grant else None), external, digest,
             state, capability, Jsonb(_evidence(evidence)) if evidence is not None else None, state),
        )  # fmt: skip
        return rid

    # ------------------------------------------------------------------ unknown outcome (STM-A-12)

    def _mark_unknown(
        self,
        conn: Conn,
        ref: ActionRef,
        run: RunRow,
        a: _Action,
        intent: _Intent,
        attempt_id: UUID,
        attempt_no: int,
        reason: str,
        cancel: bool,
        revoked: bool,
        grant: ClaimGrant | None,
    ) -> None:
        conn.execute(
            "UPDATE action_attempts SET state = 'UNKNOWN', finished_at = now(), error_code = %s, retryable = false, "
            "revision = revision + 1, updated_at = now() WHERE tenant_id = %s AND id = %s",
            (reason[:64], ref.tenant_id, attempt_id),
        )
        self._action_to(conn, ref, a, ActionEvent.OUTCOME_UNKNOWN, ActionStatus.OUTCOME_UNKNOWN)
        cap = conn.execute(
            "SELECT reconcile_support FROM capabilities WHERE tenant_id = %s AND id = %s",
            (ref.tenant_id, a.capability_id),
        ).fetchone()
        if cap is None or cap[0] == "NONE":  # no trustworthy verification: QUARANTINED (DSP-12, REC-04)
            conn.execute(
                "UPDATE resource_reservations SET state = 'QUARANTINED', quarantine_reason = %s, revision = revision + 1, "
                "updated_at = now() WHERE tenant_id = %s AND resource_key = %s AND holder_action_id = %s",
                ("UNKNOWN_OUTCOME_NO_LOOKUP", ref.tenant_id, a.resource_key, ref.action_id),
            )
        run_db.settle_budget(
            conn, ref.tenant_id, ref.run_id, BUDGET_KIND, _budget_key(ref), 1, unknown=True
        )  # never zero (DSP-13)
        conn.execute(
            "UPDATE runs SET unresolved_effect_count = unresolved_effect_count + 1 WHERE tenant_id = %s AND id = %s",
            (ref.tenant_id, ref.run_id),
        )
        run = run_db.load_run(conn, ref.tenant_id, ref.run_id)
        event = {
            RunStatus.EXECUTING: RunEvent.UNCERTAIN_EFFECT,
            RunStatus.PAUSING: RunEvent.UNKNOWN_EFFECT_FOUND,
            RunStatus.CANCEL_REQUESTED: RunEvent.EFFECT_UNRESOLVED,
            RunStatus.VERIFYING: RunEvent.VERIFICATION_DISCREPANCY,
        }.get(run.status)
        if event is not None:
            run_db.transition(
                conn,
                run,
                event,
                key=f"dispatch:{ref.action_id}:{attempt_no}:unknown",
                reason="OUTCOME_UNKNOWN",
            )
        self._audit(conn, ref, "action.unknown", reason, {"attempt_no": attempt_no})
        if grant is not None:
            self._record_boundary(conn, ref, run, grant, cancel, revoked)

    async def record_unknown(self, ref: ActionRef, grant: ClaimGrant, reason_code: str) -> ResultRecord:
        def work(conn: Conn) -> ResultRecord:
            run = run_db.load_run(conn, ref.tenant_id, ref.run_id, lock=True)
            a, intent, state = self._owned_attempt(conn, ref, grant)
            cancel, revoked = self._after_send_flags(conn, ref, a, run, grant)
            if state != "CLAIMED":
                return ResultRecord(grant.attempt_no, cancel, revoked, late=True)
            self._mark_unknown(
                conn,
                ref,
                run,
                a,
                intent,
                grant.attempt_id,
                grant.attempt_no,
                reason_code,
                cancel,
                revoked,
                grant,
            )
            return ResultRecord(grant.attempt_no, cancel, revoked)

        return await self._tx(ref.tenant_id, work)

    async def mark_claim_lost(self, ref: ActionRef) -> None:
        """REC-07, DSP-F04/F06: a claim past its deadline with no receipt is unknown. The adapter is not called."""

        def work(conn: Conn) -> None:
            run = run_db.load_run(conn, ref.tenant_id, ref.run_id, lock=True)
            a = self._action(conn, ref, lock=True)
            intent = self._intent(conn, ref, lock=True)
            if intent is None or a.status != "DISPATCHING" or intent.dispatch_state != "CLAIMED":
                return
            att = conn.execute(
                "SELECT id, attempt_no, state, (SELECT claim_deadline_at <= now() FROM action_intents "
                "WHERE tenant_id = %s AND id = %s) FROM action_attempts WHERE tenant_id = %s AND action_id = %s "
                "ORDER BY attempt_no DESC LIMIT 1 FOR UPDATE",
                (ref.tenant_id, intent.id, ref.tenant_id, ref.action_id),
            ).fetchone()
            if att is None or att[2] != "CLAIMED" or not att[3]:
                return
            self._mark_unknown(
                conn, ref, run, a, intent, att[0], int(att[1]), "CLAIM_WITHOUT_RECEIPT", False, False, None
            )

        await self._tx(ref.tenant_id, work)

    # ------------------------------------------------------------------ verification and reconciliation

    async def verify_request(self, ref: ActionRef) -> VerifyRequest | None:
        def work(conn: Conn) -> VerifyRequest | None:
            a = self._action(conn, ref)
            intent = self._intent(conn, ref)
            cap = conn.execute(
                "SELECT verification_capability_id FROM capabilities WHERE tenant_id = %s AND id = %s",
                (ref.tenant_id, a.capability_id),
            ).fetchone()
            if intent is None or cap is None or cap[0] is None:
                return None
            return VerifyRequest(
                action_id=ActionId(ref.action_id),
                verification_capability_id=CapabilityId(cap[0]),
                expected_invariant={
                    "idempotency_key": intent.idempotency_key,
                    "arguments": dict(a.arguments),
                },
            )

        return await self._tx(ref.tenant_id, work)

    async def record_verification(
        self,
        ref: ActionRef,
        outcome: VerificationOutcome,
        evidence: Mapping[str, Any],
        verification_capability_id: UUID | None,
    ) -> None:
        def work(conn: Conn) -> None:
            run = run_db.load_run(conn, ref.tenant_id, ref.run_id, lock=True)
            a = self._action(conn, ref, lock=True)
            intent = self._intent(conn, ref, lock=True)
            rec = conn.execute(
                "SELECT r.id, r.verification_state, t.attempt_no, t.id, t.claim_generation FROM receipts r "
                "JOIN action_attempts t ON t.tenant_id = r.tenant_id AND t.action_id = r.action_id AND t.id = r.attempt_id "
                "WHERE r.tenant_id = %s AND r.action_id = %s ORDER BY r.created_at DESC LIMIT 1 FOR UPDATE OF r",
                (ref.tenant_id, ref.action_id),
            ).fetchone()
            if rec is None or rec[1] != "PENDING" or a.status != "DISPATCHING" or intent is None:
                return  # set once (DSP-08): a repeat is a no-op
            conn.execute(
                "UPDATE receipts SET verification_state = %s, verification_capability_id = %s, "
                "verification_evidence = %s, verified_at = now() WHERE tenant_id = %s AND id = %s",
                (
                    outcome.value,
                    verification_capability_id,
                    Jsonb(_evidence(evidence)),
                    ref.tenant_id,
                    rec[0],
                ),
            )
            if outcome in (VerificationOutcome.VERIFIED_SUCCESS, VerificationOutcome.VERIFIED_NO_EFFECT):
                to = ActionStatus(outcome.value)
                self._action_to(conn, ref, a, ActionEvent.VERIFIED, to, "VERIFIED")
                self._release(conn, ref, a, intent, int(rec[4]), outcome.value)
                self._audit(
                    conn, ref, "action.result", outcome.value, {"attempt_no": int(rec[2]), "verified": True}
                )
            else:  # DISCREPANCY or UNKNOWN: STM-A-12 and STM-R-22, never success
                self._mark_unknown(
                    conn,
                    ref,
                    run,
                    a,
                    intent,
                    rec[3],
                    int(rec[2]),
                    "VERIFICATION_" + outcome.value,
                    False,
                    False,
                    None,
                )

        await self._tx(ref.tenant_id, work)

    async def reconcile_target(self, ref: ActionRef) -> ReconcileTarget:
        def work(conn: Conn) -> ReconcileTarget:
            a = self._action(conn, ref)
            intent = self._intent(conn, ref)
            cap = conn.execute(
                "SELECT reconcile_support, absence_is_authoritative, verification_capability_id FROM capabilities "
                "WHERE tenant_id = %s AND id = %s",
                (ref.tenant_id, a.capability_id),
            ).fetchone()
            if intent is None or cap is None:
                raise NotFound("intent or capability not found")
            return ReconcileTarget(
                intent.idempotency_key, cap[0], bool(cap[1]), cap[2], self._last_attempt(conn, ref)
            )

        return await self._tx(ref.tenant_id, work)

    async def record_reconciled(
        self,
        ref: ActionRef,
        outcome: VerificationOutcome,
        evidence: Mapping[str, Any],
        verification_capability_id: UUID | None,
    ) -> None:
        if outcome not in (VerificationOutcome.VERIFIED_SUCCESS, VerificationOutcome.VERIFIED_NO_EFFECT):
            raise StateConflict("only a verified outcome resolves an unknown effect")

        def work(conn: Conn) -> None:
            run = run_db.load_run(conn, ref.tenant_id, ref.run_id, lock=True)
            a = self._action(conn, ref, lock=True)
            intent = self._intent(conn, ref, lock=True)
            if a.status != "OUTCOME_UNKNOWN" or intent is None:
                return  # already reconciled: idempotent
            att = conn.execute(
                "SELECT id, attempt_no, claim_generation FROM action_attempts WHERE tenant_id = %s AND action_id = %s "
                "ORDER BY attempt_no DESC LIMIT 1",
                (ref.tenant_id, ref.action_id),
            ).fetchone()
            pending = conn.execute(
                "SELECT id FROM receipts WHERE tenant_id = %s AND action_id = %s AND verification_state = 'PENDING' "
                "ORDER BY created_at DESC LIMIT 1 FOR UPDATE",
                (ref.tenant_id, ref.action_id),
            ).fetchone()
            if pending is not None:
                conn.execute(
                    "UPDATE receipts SET verification_state = %s, verification_capability_id = %s, "
                    "verification_evidence = %s, verified_at = now() WHERE tenant_id = %s AND id = %s",
                    (
                        outcome.value,
                        verification_capability_id,
                        Jsonb(_evidence(evidence)),
                        ref.tenant_id,
                        pending[0],
                    ),
                )
            else:
                self._receipt(
                    conn,
                    ref,
                    None,
                    outcome.value,
                    None,
                    None,
                    verification_capability_id,
                    evidence,
                    attempt_id=att[0],
                )
            self._action_to(conn, ref, a, ActionEvent.RECONCILED, ActionStatus(outcome.value), "VERIFIED")
            self._release(conn, ref, a, intent, int(att[2]), outcome.value)
            conn.execute(
                "UPDATE runs SET unresolved_effect_count = GREATEST(unresolved_effect_count - 1, 0) "
                "WHERE tenant_id = %s AND id = %s",
                (ref.tenant_id, ref.run_id),
            )
            run = run_db.load_run(conn, ref.tenant_id, ref.run_id)
            if run.status is RunStatus.NEEDS_RECONCILIATION and run.unresolved_effect_count == 0:
                key = f"dispatch:{ref.action_id}:reconciled"
                if outcome is VerificationOutcome.VERIFIED_SUCCESS:
                    run_db.transition(conn, run, RunEvent.RECONCILED_VERIFIED, key=key)
                else:
                    to = RunStatus.CANCELLED if run.cancel_requested else RunStatus.PLANNING
                    run_db.transition(conn, run, RunEvent.RECONCILED_RESOLUTION, key=key, to=to)
            self._audit(
                conn,
                ref,
                "reconciliation.resolved",
                outcome.value,
                {"attempt_no": int(att[1]), "basis": "VERIFIED"},
            )

        await self._tx(ref.tenant_id, work)

    # ------------------------------------------------------------------ REC-03 attestation

    async def apply_resolution(self, ref: ActionRef, reconciliation_id: UUID) -> ResolutionResult:
        def work(conn: Conn) -> ResolutionResult:
            run = run_db.load_run(conn, ref.tenant_id, ref.run_id, lock=True)
            a = self._action(conn, ref, lock=True)
            rec = conn.execute(
                "SELECT resolution, state, requested_by, reason, evidence_refs FROM reconciliations "
                "WHERE tenant_id = %s AND id = %s AND action_id = %s AND run_id = %s FOR UPDATE",
                (ref.tenant_id, reconciliation_id, ref.action_id, ref.run_id),
            ).fetchone()
            if rec is None:
                raise NotFound("reconciliation request not found")
            resolution, state, requester, reason, evidence_refs = rec
            if state in ("APPLIED", "REJECTED"):
                return ResolutionResult(False, state, None, a.status)  # idempotent repeat
            if resolution == "VERIFY_NOW":
                return ResolutionResult(False, "NOT_ATTESTATION", None, a.status)
            code = self._attestation_refusal(conn, ref, run, a, resolution, requester, evidence_refs)
            if code is not None:
                conn.execute(
                    "UPDATE reconciliations SET state = 'REJECTED', reject_reason_code = %s, resolved_at = now() "
                    "WHERE tenant_id = %s AND id = %s",
                    (code, ref.tenant_id, reconciliation_id),
                )
                self._audit(conn, ref, "reconciliation.rejected", code, {"resolution": resolution})
                return ResolutionResult(False, "REJECTED", code, a.status)
            intent = self._intent(conn, ref, lock=True)
            if intent is None:
                raise StateConflict("no recorded intent for this action")
            target = {
                "CONFIRM_SUCCESS": ActionStatus.VERIFIED_SUCCESS,
                "CONFIRM_NO_EFFECT": ActionStatus.VERIFIED_NO_EFFECT,
                "MARK_FAILED": ActionStatus.FAILED,
            }[resolution]
            att = conn.execute(
                "SELECT id, attempt_no, claim_generation FROM action_attempts WHERE tenant_id = %s AND action_id = %s "
                "ORDER BY attempt_no DESC LIMIT 1",
                (ref.tenant_id, ref.action_id),
            ).fetchone()
            self._attest_receipt(conn, ref, att[0], requester, reason)
            self._action_to(conn, ref, a, ActionEvent.RECONCILED, target, "MANUAL_ATTESTATION")
            self._release(conn, ref, a, intent, int(att[2]), "AUTHORIZED_RESOLUTION")
            conn.execute(
                "UPDATE runs SET unresolved_effect_count = GREATEST(unresolved_effect_count - 1, 0) "
                "WHERE tenant_id = %s AND id = %s",
                (ref.tenant_id, ref.run_id),
            )
            conn.execute(
                "UPDATE reconciliations SET state = 'APPLIED', resolution_basis = 'MANUAL_ATTESTATION', "
                "resolved_at = now() WHERE tenant_id = %s AND id = %s",
                (ref.tenant_id, reconciliation_id),
            )
            run = run_db.load_run(conn, ref.tenant_id, ref.run_id)
            if run.status is RunStatus.NEEDS_RECONCILIATION and run.unresolved_effect_count == 0:
                key = f"dispatch:{ref.action_id}:attested"
                if (
                    target is ActionStatus.VERIFIED_SUCCESS
                ):  # STM-R-23: onward to VERIFYING, never to COMPLETED here
                    run_db.transition(conn, run, RunEvent.RECONCILED_VERIFIED, key=key)
                elif run.cancel_requested:
                    run_db.transition(
                        conn, run, RunEvent.RECONCILED_RESOLUTION, key=key, to=RunStatus.CANCELLED
                    )
                elif target is ActionStatus.FAILED:
                    run_db.transition(
                        conn,
                        run,
                        RunEvent.RECONCILED_RESOLUTION,
                        key=key,
                        to=RunStatus.FAILED,
                        reason="ACTION_FAILED",
                    )
                else:
                    run_db.transition(
                        conn, run, RunEvent.RECONCILED_RESOLUTION, key=key, to=RunStatus.PLANNING
                    )
            self._audit(
                conn,
                ref,
                "reconciliation.resolved",
                resolution,
                {"basis": "MANUAL_ATTESTATION", "reconciliation_id": str(reconciliation_id)},
            )
            return ResolutionResult(True, "APPLIED", None, target.value)

        return await self._tx(ref.tenant_id, work)

    @staticmethod
    def _attestation_refusal(
        conn: Conn, ref: ActionRef, run: RunRow, a: _Action, resolution: str, requester: UUID, evidence: Any
    ) -> str | None:
        if a.status != "OUTCOME_UNKNOWN":
            return "ACTION_NOT_UNKNOWN"
        if not evidence and resolution in ("CONFIRM_SUCCESS", "CONFIRM_NO_EFFECT"):
            return "EVIDENCE_REQUIRED"  # the endpoint cannot force success without evidence input (REC-03)
        involved = conn.execute(
            "SELECT (SELECT requested_by FROM runs WHERE tenant_id = %s AND id = %s) = %s OR EXISTS ("
            "SELECT 1 FROM approvals WHERE tenant_id = %s AND action_id = %s AND maker_principal_id = %s)",
            (ref.tenant_id, ref.run_id, requester, ref.tenant_id, ref.action_id, requester),
        ).fetchone()
        if involved is not None and involved[0]:
            return "SELF_ATTESTATION_FORBIDDEN"  # A2-18: the maker or the run requester cannot attest
        principal = conn.execute(
            "SELECT status FROM principals WHERE tenant_id = %s AND id = %s", (ref.tenant_id, requester)
        ).fetchone()
        if principal is None or principal[0] != "ACTIVE":
            return "ATTESTER_NOT_ACTIVE"
        return None

    def _attest_receipt(
        self, conn: Conn, ref: ActionRef, attempt_id: UUID, attester: UUID, reason: str
    ) -> None:
        """An attested receipt carries `attested_by` and no verification capability, and is never VERIFIED_*."""
        pending = conn.execute(
            "SELECT id FROM receipts WHERE tenant_id = %s AND action_id = %s AND verification_state = 'PENDING' "
            "ORDER BY created_at DESC LIMIT 1 FOR UPDATE",
            (ref.tenant_id, ref.action_id),
        ).fetchone()
        if pending is not None:
            conn.execute(
                "UPDATE receipts SET verification_state = 'UNKNOWN', attested_by = %s, attestation_reason = %s, "
                "verified_at = now() WHERE tenant_id = %s AND id = %s",
                (attester, reason, ref.tenant_id, pending[0]),
            )
            return
        conn.execute(
            "INSERT INTO receipts (tenant_id, id, action_id, attempt_id, verification_state, attested_by, "
            "attestation_reason, verified_at) VALUES (%s, %s, %s, %s, 'UNKNOWN', %s, %s, now())",
            (ref.tenant_id, uuid4(), ref.action_id, attempt_id, attester, reason),
        )
