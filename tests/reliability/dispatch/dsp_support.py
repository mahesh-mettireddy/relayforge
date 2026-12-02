"""Scenario builders, a real-HTTP write adapter for the example ticket service, and fault injection (test code only).

Oracles come from LLD DSP-*, STM-A/STM-P and SECURITY SEC-30, not from observed behaviour.
"""
import asyncio
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import psycopg
from evaldb import (
    SPLIT_HOLDOUT,
    activation_stores,
    ctx_of,
    declared_thresholds,
    in_future,
    prepare_world,
    register,
    run_eval,
)
from psycopg.types.json import Jsonb

from relayforge.application.dispatch import ActionRef, DispatchExecutor, derive_idempotency_key
from relayforge.application.ports.types import (
    ClaimExpectations,
    DispatchOutcome,
    DispatchResult,
    PolicyDecision,
    PolicyOutcome,
    PolicyRequest,
    ReconcileLookup,
    ReconcileOutcome,
    ReconcileResult,
    VerificationOutcome,
    VerificationResult,
    VerifyRequest,
    WriteCall,
    WriteGuarantees,
)
from relayforge.domain.hashing import (
    ActionHashDocument,
    BoundResource,
    DependencyEntry,
    action_hash,
    dependency_vector_hash,
)
from relayforge.domain.ids import TenantContext
from relayforge.infrastructure.activation import PublishRequest
from relayforge.worker.activities.dispatch_db import PgDispatchStore

BUDGET_KINDS = ("TOKENS", "COST", "WALL_TIME_MS", "STEPS", "MODEL_CALLS", "TOOL_CALLS", "RETRIES", "OUTPUT_BYTES")


class WorkerCrash(BaseException):  # noqa: N818 - BaseException on purpose: nothing in the executor may swallow it
    """Simulates the worker process dying at a boundary. Not an Exception, so no handler converts it."""


@dataclass
class Scenario:
    t: SimpleNamespace
    run: uuid.UUID
    action: uuid.UUID
    cap: uuid.UUID
    approval: uuid.UUID | None
    ref: ActionRef
    expected: ClaimExpectations
    args: dict[str, str]
    key: str


def allow(version: int = 1) -> PolicyDecision:
    return PolicyDecision(PolicyOutcome.ALLOW, ["test"], version)


def needs_approval(version: int = 1) -> PolicyDecision:
    return PolicyDecision(PolicyOutcome.APPROVAL_REQUIRED, ["test"], version)


class FixedPolicy:
    def __init__(self, decision: PolicyDecision | None = None) -> None:
        self.decision = decision or allow()
        self.calls = 0

    async def evaluate(self, ctx: TenantContext, request: PolicyRequest) -> PolicyDecision:
        self.calls += 1
        return self.decision


def hash_document(t: SimpleNamespace, run: uuid.UUID, cap: uuid.UUID, conn: "psycopg.Connection", *,
                  args: dict[str, Any], resource_key: str, bound: list[tuple[uuid.UUID, int]],
                  expected_revision: str | None = None, mode: str = "live") -> bytes:
    """The canonical hash the way DATA-HSH-01 and the store derive it."""
    row = conn.execute(
        "SELECT c.capability_version, c.connector_revision_id, cr.config_hash, cr.adapter_fingerprint "
        "FROM capabilities c JOIN connector_revisions cr ON cr.tenant_id = c.tenant_id AND cr.id = c.connector_revision_id "
        "WHERE c.tenant_id = %s AND c.id = %s", (t.tenant, cap)).fetchone()
    assert row is not None
    contract_rev = conn.execute("SELECT contract_revision_id FROM runs WHERE id = %s", (run,)).fetchone()
    assert contract_rev is not None
    return action_hash(ActionHashDocument(
        tenant_id=t.tenant, run_id=run, capability_id=cap, capability_version=int(row[0]),
        connector_revision_id=row[1], connector_config_hash=bytes(row[2]).hex(), adapter_fingerprint=row[3],
        contract_revision_id=contract_rev[0], mode=mode, effect_class="WRITE", risk_class="HIGH",
        destination="ticket-service", resource_key=resource_key, expected_resource_revision=expected_revision,
        bound_resources=[BoundResource(e, r) for e, r in bound], arguments=args))


def make_scenario(admin: "psycopg.Connection", t: SimpleNamespace, *, approval: bool = True,
                  reconcile_support: str = "LOOKUP_BY_IDEMPOTENCY_KEY", status: str = "AUTHORIZED",
                  run_status: str = "EXECUTING", resource_key: str | None = None, checked: bool = True,
                  absence_authoritative: bool = True, approval_status: str = "APPROVED") -> Scenario:
    """A LIVE EXECUTING run with one AUTHORIZED write action, an APPROVED approval bound to its exact hash, an
    ACTIVE activation that covers the capability, a CURRENT policy dependency, and budgets."""
    cap = uuid.uuid4()
    admin.execute(
        "INSERT INTO capabilities (tenant_id, id, connector_revision_id, capability_key, capability_version, "
        "effect_class, credential_class, risk_class, idempotency_support, reconcile_support, external_fencing, "
        "descriptor, descriptor_hash, verification_capability_id, absence_is_authoritative) "
        "VALUES (%s, %s, %s, %s, 1, 'WRITE', 'WRITE', 'HIGH', 'KEY', %s, 'NONE', %s, %s, %s, %s)",
        (t.tenant, cap, t.connector_rev, f"tickets.create.{cap.hex[:8]}", reconcile_support,
         Jsonb({"destination": "ticket-service"}), os.urandom(32), t.read_cap, absence_authoritative))
    admin.execute("INSERT INTO contract_revision_capabilities (tenant_id, contract_revision_id, capability_id) "
                  "VALUES (%s, %s, %s)", (t.tenant, t.contract_rev, cap))
    run = uuid.uuid4()
    admin.execute(
        "INSERT INTO runs (tenant_id, id, workflow_id, contract_revision_id, mode, status, goal, submission_operation, "
        "submission_key, request_hash, requested_by, command_seq_next) "
        "VALUES (%s, %s, %s, %s, 'live', %s, 'synthetic goal', 'POST /v1/runs', %s, %s, %s, 1)",
        (t.tenant, run, f"rf-run-{t.tenant}-{run}", t.contract_rev, run_status, f"{t.maker}:{run}", os.urandom(32),
         t.maker))
    for kind in BUDGET_KINDS:
        limit = 3_600_000 if kind == "WALL_TIME_MS" else 1000
        admin.execute("INSERT INTO run_budgets (tenant_id, run_id, kind, limit_value, currency, ceiling) "
                      "VALUES (%s, %s, %s, %s, %s, %s)", (t.tenant, run, kind, limit, "USD" if kind == "COST" else None,
                                                          limit * 2))
    admin.execute("INSERT INTO plan_revisions (tenant_id, id, run_id, revision_no, goal_revision, plan, plan_hash, "
                  "created_by_kind) VALUES (%s, %s, %s, 1, 1, '{}', %s, 'PLANNER')", (t.tenant, uuid.uuid4(), run, os.urandom(32)))
    admin.execute("UPDATE runs SET current_plan_revision = 1 WHERE tenant_id = %s AND id = %s", (t.tenant, run))
    step = uuid.uuid4()
    admin.execute("INSERT INTO steps (tenant_id, id, run_id, plan_revision_no, step_no, kind, state) "
                  "VALUES (%s, %s, %s, 1, 1, 'WRITE', 'PENDING')", (t.tenant, step, run))

    action = uuid.uuid4()
    reference = f"INV-{action.hex[:12]}"
    args = {"reference": reference, "title": "Reconcile invoice", "body": "amount mismatch", "priority": "high"}
    rkey = resource_key or f"ticket:{action}"
    bound = [(t.entity, 1)] if approval else []
    digest = hash_document(t, run, cap, admin, args=args, resource_key=rkey, bound=bound)
    entries = (DependencyEntry("POLICY", str(t.policy), 1),)
    dep_hash = dependency_vector_hash(entries, 1)
    admin.execute(
        "INSERT INTO action_proposals (tenant_id, id, run_id, plan_revision_no, step_id, proposal_id, capability_id, "
        "effect_class, status, arguments, arguments_classification, canonical_hash, hash_version, resource_key, "
        "desired_outcome, justification, risk_class, dependency_vector_hash, idempotency_key) "
        "VALUES (%s, %s, %s, 1, %s, %s, %s, 'WRITE', %s, %s, 'INTERNAL', %s, 1, %s, 'o', 'j', 'HIGH', %s, %s)",
        (t.tenant, action, run, step, uuid.uuid4(), cap, status, Jsonb(args), digest, rkey, dep_hash, f"act-{action}"))
    appr: uuid.UUID | None = None
    if approval:
        appr = uuid.uuid4()
        admin.execute(
            "INSERT INTO approvals (tenant_id, id, action_id, run_id, status, action_hash, hash_version, bound_resources, "
            "dependency_vector, dependency_vector_hash, revocation_epoch, maker_principal_id, scope, expires_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, 1, %s, %s, %s, 1, %s, '{}', %s)",
            (t.tenant, appr, action, run, approval_status, digest, Jsonb([{"entity_id": str(t.entity), "revision_no": 1}]),
             Jsonb([{"dep_type": "POLICY", "dep_id": str(t.policy), "revision_no": 1}]), dep_hash, t.maker,
             datetime.now(UTC) + timedelta(hours=1)))
        if checked and approval_status == "APPROVED":
            admin.execute(
                "INSERT INTO approval_decisions (tenant_id, id, approval_id, decision, actor_kind, actor_principal_id, "
                "maker_principal_id, expected_approval_revision, bound_action_hash) "
                "VALUES (%s, %s, %s, 'APPROVE', 'HUMAN', %s, %s, 1, %s)",
                (t.tenant, uuid.uuid4(), appr, t.checker, t.maker, digest))
    activate(admin, t)
    return Scenario(t, run, action, cap, appr, ActionRef(t.tenant, run, action),
                    ClaimExpectations(digest, dep_hash, appr, 1), args, derive_idempotency_key(t.tenant, action))


def activate(admin: "psycopg.Connection", t: SimpleNamespace, expires: datetime | None = None) -> uuid.UUID:
    """A real activation of the tenant's contract revision (TASK-37): the holdout evaluation runs once per tenant,
    every capability of the contract revision becomes a CURRENT dependency, and a new activation covering all of
    them replaces the previous one. The claim re-derives its manifest from the authoritative rows (INV-15)."""
    env = SimpleNamespace(dsn=t.dsn)
    if not hasattr(t, "holdout_run"):
        prepare_world(env, t)
        with ThreadPoolExecutor(1) as pool:  # run_eval drives its own event loop, and the tests already run in one
            t.holdout_run, _ = pool.submit(
                run_eval, env, t, register(env, t), thresholds=declared_thresholds(), splits=(SPLIT_HOLDOUT,)
            ).result()
    for cap_id, version in admin.execute(
        "SELECT c.id, c.capability_version FROM contract_revision_capabilities x JOIN capabilities c "
        "ON c.tenant_id = x.tenant_id AND c.id = x.capability_id WHERE x.tenant_id = %s AND x.contract_revision_id = %s",
        (t.tenant, t.contract_rev)).fetchall():
        admin.execute(
            "INSERT INTO dependency_versions (tenant_id, dep_type, dep_id, current_revision_no, state) "
            "VALUES (%s, 'CAPABILITY', %s, %s, 'CURRENT') ON CONFLICT DO NOTHING", (t.tenant, cap_id, version))
    admin.execute("UPDATE activations SET status = 'REVOKED', revoked_at = now(), revoked_by = %s, "
                  "revoke_reason = 'replaced' WHERE tenant_id = %s AND status = 'ACTIVE'", (t.checker, t.tenant))
    api, _ = activation_stores(env)
    published = api.publish(ctx_of(t, t.checker), PublishRequest(t.contract_rev, t.holdout_run, expires or in_future()))
    t.activation = published.activation_id
    return published.activation_id  # type: ignore[no-any-return]


def tamper(admin: "psycopg.Connection", table: str, trigger: str, query: str, *params: Any) -> None:
    """Simulate a bypass of the immutability trigger (an attacker with table ownership, or a defect), so the executor's
    own recomputation is proven as the second line of defence. Only the owner can switch the trigger off, and it
    is switched back on at once."""
    admin.execute(f"ALTER TABLE {table} DISABLE TRIGGER {trigger}")  # noqa: S608 - constants of the test
    try:
        admin.execute(query, params)
    finally:
        admin.execute(f"ALTER TABLE {table} ENABLE TRIGGER {trigger}")  # noqa: S608


def revoke_approval(admin: "psycopg.Connection", sc: Scenario) -> None:
    """The legal path (V2-N01): the status move and its REVOKE decision row commit together."""
    with admin.transaction():
        rev, digest, maker = admin.execute(
            "SELECT revision, action_hash, maker_principal_id FROM approvals WHERE id = %s", (sc.approval,)
        ).fetchone()  # type: ignore[misc]
        admin.execute("UPDATE approvals SET status = 'REVOKED' WHERE id = %s", (sc.approval,))
        admin.execute(
            "INSERT INTO approval_decisions (tenant_id, id, approval_id, decision, actor_kind, maker_principal_id, "
            "expected_approval_revision, bound_action_hash, reason_code) "
            "VALUES (%s, %s, %s, 'REVOKE', 'SYSTEM', %s, %s, %s, 'TEST_REVOKE')",
            (sc.t.tenant, uuid.uuid4(), sc.approval, maker, rev, digest),
        )


def decide_approval(admin: "psycopg.Connection", sc: Scenario, decision: str, by: uuid.UUID) -> None:
    """The legal path for a PENDING approval (V2-N01): status move and decision row commit together."""
    status = {"APPROVE": "APPROVED", "REJECT": "REJECTED"}[decision]
    with admin.transaction():
        rev, digest, maker = admin.execute(
            "SELECT revision, action_hash, maker_principal_id FROM approvals WHERE id = %s", (sc.approval,)
        ).fetchone()  # type: ignore[misc]
        admin.execute("UPDATE approvals SET status = %s WHERE id = %s", (status, sc.approval))
        admin.execute(
            "INSERT INTO approval_decisions (tenant_id, id, approval_id, decision, actor_kind, actor_principal_id, "
            "maker_principal_id, expected_approval_revision, bound_action_hash) "
            "VALUES (%s, %s, %s, %s, 'HUMAN', %s, %s, %s, %s)",
            (sc.t.tenant, uuid.uuid4(), sc.approval, decision, by, maker, rev, digest),
        )


def add_command(admin: "psycopg.Connection", sc: Scenario, ctype: str, expected_revision: int | None = None) -> None:
    """Persist a command the way the API does: next sequence from the run row, state PERSISTED."""
    seq = admin.execute(
        "UPDATE runs SET command_seq_next = command_seq_next + 1 WHERE tenant_id = %s AND id = %s "
        "RETURNING command_seq_next - 1", (sc.t.tenant, sc.run)).fetchone()[0]  # type: ignore[index]
    admin.execute(
        "INSERT INTO commands (tenant_id, id, run_id, command_id, command_seq, command_type, state, "
        "expected_control_revision, payload, request_hash, requested_by) "
        "VALUES (%s, %s, %s, %s, %s, %s, 'PERSISTED', %s, '{}', %s, %s)",
        (sc.t.tenant, uuid.uuid4(), sc.run, uuid.uuid4(), seq, ctype, expected_revision, os.urandom(32), sc.t.maker))


def run_status(admin: "psycopg.Connection", sc: Scenario) -> tuple[str, str | None, int]:
    r = admin.execute("SELECT status, status_reason, control_revision FROM runs WHERE id = %s", (sc.run,)).fetchone()
    assert r is not None
    return str(r[0]), r[1], int(r[2])


def row(admin: "psycopg.Connection", query: str, *params: Any) -> tuple[Any, ...] | None:
    return admin.execute(query, params).fetchone()


def action_status(admin: "psycopg.Connection", sc: Scenario) -> str:
    r = row(admin, "SELECT status FROM action_proposals WHERE id = %s", sc.action)
    assert r is not None
    return str(r[0])


def count(admin: "psycopg.Connection", table: str, sc: Scenario) -> int:
    r = row(admin, f"SELECT count(*) FROM {table} WHERE action_id = %s", sc.action)  # noqa: S608 - fixed table names
    assert r is not None
    return int(r[0])


def audit_types(admin: "psycopg.Connection", sc: Scenario) -> list[str]:
    return [r[0] for r in admin.execute(
        "SELECT event_type FROM audit_events WHERE action_id = %s ORDER BY created_at, id", (sc.action,)).fetchall()]


def reservation(admin: "psycopg.Connection", sc: Scenario) -> tuple[Any, ...] | None:
    return row(admin, "SELECT state, generation, holder_action_id, released_basis FROM resource_reservations "
                      "WHERE tenant_id = %s AND resource_key = (SELECT resource_key FROM action_proposals WHERE id = %s)",
               sc.t.tenant, sc.action)


def budget(admin: "psycopg.Connection", sc: Scenario, kind: str = "TOOL_CALLS") -> tuple[int, int]:
    r = row(admin, "SELECT reserved, consumed FROM run_budgets WHERE run_id = %s AND kind = %s", sc.run, kind)
    assert r is not None
    return int(r[0]), int(r[1])


# ------------------------------------------------------------------ the ticket service as a write adapter

class TicketAdapter:
    """Write adapter, reconciler and verifier against the real example ticket service over HTTP.

    The classification follows DSP-07: a response that proves the target refused is a definitive failure, a
    connection that was never opened is NOT_SENT, anything after the request left is UNKNOWN."""

    def __init__(self, base: str, read: str, write: str, *, timeout: float = 5.0) -> None:
        self.base, self._read, self._write, self.timeout = base, read, write, timeout
        self.sent: list[str] = []  # idempotency keys of every request that left this adapter

    def guarantees(self) -> WriteGuarantees:
        return WriteGuarantees(idempotent=True, fencing=False, reconcile=True)

    async def validate(self, call: WriteCall) -> Any:  # not used by the executor
        raise NotImplementedError

    def _http(self, method: str, path: str, token: str, body: dict[str, Any] | None = None,
              headers: dict[str, str] | None = None, timeout: float | None = None) -> tuple[int, dict[str, Any]]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)  # noqa: S310 - fixed local URL
        req.add_header("Authorization", f"Bearer {token}")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:  # noqa: S310
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def _post(self, call: WriteCall) -> tuple[int, dict[str, Any]]:
        self.sent.append(call.idempotency_key)
        return self._http("POST", "/tickets", self._write, dict(call.arguments),
                          {"Idempotency-Key": call.idempotency_key})

    async def dispatch(self, ctx: TenantContext, call: WriteCall) -> DispatchResult:
        status, body = await asyncio.to_thread(self._post, call)
        if status in (200, 201):
            return DispatchResult(DispatchOutcome.SUCCESS_REPORTED, {"external_reference": str(body["id"])})
        if status in (400, 401, 403, 409, 411, 413, 415):
            return DispatchResult(DispatchOutcome.DEFINITIVE_FAILURE, {"error_code": f"HTTP_{status}", "retryable": False})
        return DispatchResult(DispatchOutcome.UNKNOWN)

    # reconcile and verify use the READ credential only (D-A21)
    async def lookup(self, ctx: TenantContext, request: ReconcileLookup) -> ReconcileResult:
        q = urllib.parse.urlencode({"idempotency_key": request.idempotency_key})
        status, body = await asyncio.to_thread(self._http, "GET", "/tickets?" + q, self._read)
        if status != 200:
            return ReconcileResult(ReconcileOutcome.INCONCLUSIVE)
        items = body["items"]
        if not items:
            return ReconcileResult(ReconcileOutcome.ABSENT, {"lookup": "idempotency_key", "items": 0})
        return ReconcileResult(ReconcileOutcome.FOUND, {"lookup": "idempotency_key", "ticket_id": items[0]["id"]})

    async def verify(self, ctx: TenantContext, request: VerifyRequest) -> VerificationResult:
        q = urllib.parse.urlencode({"idempotency_key": request.expected_invariant["idempotency_key"]})
        status, body = await asyncio.to_thread(self._http, "GET", "/tickets?" + q, self._read)
        if status != 200:
            return VerificationResult(VerificationOutcome.UNKNOWN)
        if not body["items"]:  # the write was reported done: a missing ticket is a discrepancy
            return VerificationResult(VerificationOutcome.DISCREPANCY, {"items": 0})
        item = body["items"][0]
        wanted = request.expected_invariant["arguments"]
        if all(item.get(k) == v for k, v in wanted.items()):
            return VerificationResult(VerificationOutcome.VERIFIED_SUCCESS, {"ticket_id": item["id"]})
        return VerificationResult(VerificationOutcome.DISCREPANCY, {"ticket_id": item["id"]})

    def tickets_for(self, reference: str) -> list[dict[str, Any]]:
        q = urllib.parse.urlencode({"reference": reference})
        return self._http("GET", "/tickets?" + q, self._read)[1]["items"]  # type: ignore[no-any-return]


class FaultyAdapter:
    """Wraps a real adapter. `after_send`: the request reaches the service and is processed, then the caller sees a
    connection failure (the response is lost). `never_connect`: nothing leaves."""

    def __init__(self, inner: TicketAdapter, fault: str | None = None) -> None:
        self.inner, self.fault = inner, fault
        self.calls = 0

    def guarantees(self) -> WriteGuarantees:
        return self.inner.guarantees()

    async def validate(self, call: WriteCall) -> Any:
        return await self.inner.validate(call)

    async def dispatch(self, ctx: TenantContext, call: WriteCall) -> DispatchResult:
        self.calls += 1
        if self.fault == "after_send":
            await self.inner.dispatch(ctx, call)
            raise ConnectionResetError("response lost")
        if self.fault == "never_connect":
            return DispatchResult(DispatchOutcome.NOT_SENT, {"error_code": "CONNECT_REFUSED", "retryable": True})
        if self.fault == "timeout":
            await self.inner.dispatch(ctx, call)
            await asyncio.sleep(60)
        return await self.inner.dispatch(ctx, call)


def store(db: SimpleNamespace, **kw: Any) -> PgDispatchStore:
    return PgDispatchStore(db.dsn["rf_worker"], **kw)


def executor(db: SimpleNamespace, adapter: Any, *, worker: str = "worker-1", policy: FixedPolicy | None = None,
             boundary: Any = None, timeout: float = 5.0, margin: float = 5.0, **kw: Any) -> DispatchExecutor:
    return DispatchExecutor(store(db), adapter, policy or FixedPolicy(), worker_id=worker, adapter_timeout=timeout,
                            claim_margin=margin, verifier=kw.pop("verifier", None), reconciler=kw.pop("reconciler", None),
                            boundary=boundary, **kw)


def assert_nothing_held(admin: "psycopg.Connection", sc: Scenario, adapter: TicketAdapter) -> None:
    """A refused claim holds nothing (STM-A-15): no attempt, no reservation, no budget, no consumed approval, no send."""
    assert count(admin, "action_attempts", sc) == 0
    r = reservation(admin, sc)
    assert r is None or r[0] != "HELD"
    assert budget(admin, sc) == (0, 0)
    if sc.approval is not None:
        r2 = row(admin, "SELECT status, consumed_logical_action_id FROM approvals WHERE id = %s", sc.approval)
        assert r2 is not None and r2[1] is None and r2[0] != "CONSUMED"
    assert adapter.sent == []
    assert adapter.tickets_for(sc.args["reference"]) == []
