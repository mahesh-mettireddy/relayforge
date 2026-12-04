"""Deterministic execution of a published contract (ADR-29). Runs as rf_worker.

`run.deterministic_plan` derives the steps of a run from the stored step graph of its contract revision, once.
Three steps run through the existing `run.execute_step` (so budgets, events, pause, cancel and the
terminal rules are the ones of every other run):

- INPUTS (READ): the baseline output, the settlement file and the frozen ledger snapshot through the file
  capability, and the approved named query through the SQL capability. Every read goes through the Forge
  registry (registration, default-deny policy, input validation, output privacy filter). The filtered result
  is stored as an artifact with its provenance and content hash.
- COMPUTE (READ): `compute.match_records` over the stored inputs, through the same registry. The candidate
  result is stored with the hash of the exact arguments.
- COMPARE (VERIFY): `run_shadow` over the stored inputs and the stored candidate. Nothing is read twice, so
  both sides of the comparison see the same snapshot. The report is stored with its content hash.

Every step first loads the binding again from stored state, so a revocation, a policy change, a newer
connector revision or a changed contract is seen at the next step boundary. Persistence is idempotent: the
artifact ids derive from (tenant, run, name), the audit rows and events carry a transition key, and a
retried or resumed step finds what exists and does not read or write it again. A comparison that is
INCONCLUSIVE ends the run FAILED with `SHADOW_INCONCLUSIVE`. The report with the reason codes stays stored.

The optional explanation step is advisory. It runs only when the contract asks for it, never changes the
deterministic outcome, and an unavailable model is recorded as such (MODEL_UNAVAILABLE), never replaced.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, TypeVar

import psycopg
from psycopg.types.json import Jsonb
from temporalio import activity

from relayforge.application.ports.core import PrivacyFilter
from relayforge.application.ports.secrets import SecretResolver
from relayforge.application.ports.types import ReadCall, ReadResult
from relayforge.application.shadow import CapabilityRef, Outcome, ShadowSpec, candidate_arguments, run_shadow
from relayforge.application.shadow.compare import ShadowInputError
from relayforge.application.shadow.plan import (
    MIXED_MODE,
    PlanInvalid,
    is_deterministic,
    mixed_mode_reason,
    parse_plan,
)
from relayforge.domain.ids import PrincipalId, TenantContext, TenantId
from relayforge.domain.run import TERMINAL, RunStatus
from relayforge.domain.values import RunMode
from relayforge.forge.errors import ForgeError
from relayforge.forge.registry import ForgeRegistry, ReadAuthorization
from relayforge.infrastructure.db.tenant_context import tenant_transaction
from relayforge.infrastructure.shadow.store import (
    ArtifactCorrupt,
    Stored,
    artifact_id,
    get_artifact,
    put_artifact,
    strictest,
)
from relayforge.worker.activities import run_db
from relayforge.worker.activities.run_db import Conn
from relayforge.worker.activities.run_lifecycle import ReadStepResult, RunActivities, _try_reserve
from relayforge.worker.activities.shadow_adapters import BoundCapability, FileRoots
from relayforge.worker.activities.shadow_binding import Binding, BindingRefused, build_forge, load_binding
from relayforge.worker.activities.shadow_explain import ExplainInput, ShadowExplainActivities
from relayforge.worker.workflows.run import (
    DETERMINISTIC_EXPLAIN,
    DETERMINISTIC_PLAN,
    DETERMINISTIC_SKIP_EXPLAIN,
    DeterministicReply,
    PlanOutcome,
    RunRef,
    RunSnapshot,
    StepRef,
)

log = logging.getLogger(__name__)
T = TypeVar("T")

ROLE_KEY = "deterministic_role"
INPUTS, COMPUTE, COMPARE, EXPLAIN = "INPUTS", "COMPUTE", "COMPARE", "EXPLAIN"
_STEPS = ((INPUTS, "READ"), (COMPUTE, "READ"), (COMPARE, "VERIFY"))
INPUT_NAMES = ("baseline", "left", "snapshot", "ledger")
CANDIDATE = "candidate"
REPORT = "comparison.report"
INCONCLUSIVE = "SHADOW_INCONCLUSIVE"


class ReplayedFailure(ForgeError):
    """A stored failure of an earlier step, replayed to the comparison so it reports INCONCLUSIVE."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def sha256_of(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def record_once(
    conn: Conn, tid: uuid.UUID, rid: uuid.UUID, sid: uuid.UUID | None, key: str, event_type: str,
    reason: str | None, data: dict[str, Any],
) -> bool:  # fmt: skip
    """One run event and one audit row per logical key, whatever the number of attempts."""
    if not run_db.record_key(conn, tid, "RUN", rid, key):
        return False
    revision = run_db.load_run(conn, tid, rid).control_revision
    run_db.append_event(conn, tid, rid, revision, event_type, data, sid)
    run_db.audit(conn, tid, rid, event_type, reason, data)
    return True


class DeterministicStepExecutor:
    """Executes the INPUTS, COMPUTE and COMPARE steps. The adapter calls happen outside any database
    transaction (INV-02)."""

    def __init__(
        self, dsn: str, secrets: SecretResolver, privacy: PrivacyFilter, roots: FileRoots,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:  # fmt: skip
        self._dsn, self._secrets, self._privacy, self._roots, self._clock = (
            dsn,
            secrets,
            privacy,
            roots,
            clock,
        )

    async def _tx(self, tenant: uuid.UUID, work: Callable[[Conn], T]) -> T:
        def run() -> T:
            with psycopg.connect(self._dsn) as conn, tenant_transaction(conn, tenant):
                return work(conn)

        return await asyncio.to_thread(run)

    async def execute(
        self, tenant_id: uuid.UUID, run_id: uuid.UUID, step_id: uuid.UUID, role: str
    ) -> ReadStepResult:
        try:
            binding = await self._tx(tenant_id, lambda c: load_binding(c, tenant_id, run_id))
            forge = build_forge(binding, self._secrets, self._privacy, self._roots)
            if role == INPUTS:
                return await self._inputs(binding, forge, step_id)
            if role == COMPUTE:
                return await self._compute(binding, forge, step_id)
            if role == COMPARE:
                return await self._compare(binding, forge, step_id)
        except BindingRefused as refused:
            log.warning("deterministic step %s of run %s refused: %s", role, run_id, refused.code)
            return ReadStepResult(False, refused.code)
        except ForgeError as err:
            # Code, run id and the error text only. Forge messages never carry credentials or data.
            log.warning("deterministic step %s of run %s failed: %s (%s)", role, run_id, _code(err), err)
            return ReadStepResult(False, _code(err))
        except (ArtifactCorrupt, KeyError, TypeError, ValueError, StopIteration, AssertionError) as err:
            # Stored state that cannot be used never gets better by trying again (B1-03): a typed failure.
            code = "ARTIFACT_CORRUPT" if isinstance(err, ArtifactCorrupt) else "STORED_INPUT_INVALID"
            log.warning("step %s of run %s failed: %s (%s)", role, run_id, code, type(err).__name__)
            return ReadStepResult(False, code)
        return ReadStepResult(False, "DETERMINISTIC_ROLE_UNKNOWN")

    # ------------------------------------------------------------------ INPUTS
    async def _inputs(self, b: Binding, forge: ForgeRegistry, sid: uuid.UUID) -> ReadStepResult:
        spec, tid, rid = b.spec, b.tenant_id, b.run_id
        caps = {c.capability_id: c for c in b.capabilities}
        ledger_args = {"query": spec.right_query, "params": dict(spec.right_query_params)}
        calls = {
            "baseline": _call(spec.file_cap, {"path": spec.baseline_file}, spec),
            "left": _call(spec.file_cap, {"path": spec.left_file}, spec),
            "snapshot": _call(spec.file_cap, {"path": spec.right_snapshot_file}, spec),
            "ledger": _call(spec.query_cap, ledger_args, spec),
        }
        stored = await self._tx(
            tid, lambda c: {n: get_artifact(c, tid, rid, f"input.{n}") for n in INPUT_NAMES}
        )
        ctx = _ctx(b, sid)
        auth = ReadAuthorization(RunMode.SHADOW, b.grants)
        for name in INPUT_NAMES:
            if stored[name] is not None:
                continue  # a retry or a resumed worker: the first read is the snapshot of this run
            result = await forge.read(ctx, calls[name], auth)
            cap = caps[calls[name].capability_id]
            doc = _read_doc(name, cap, result, sid, b.plan.exact_fields)
            sensitivity = strictest(_classification(cap))
            kind = "RESPONSE" if name == "ledger" else "INPUT_FILE"
            stored[name] = await self._tx(
                tid,
                lambda c, n=name, d=doc, s=sensitivity, k=kind: put_artifact(  # type: ignore[misc]
                    c, tid, rid, b.principal_id, f"input.{n}", k, d, s
                ),
            )
        got = {n: s for n, s in stored.items() if s is not None}
        summary = [
            {"name": n, "artifact_id": str(s.artifact_id), "sha256": s.sha256, "source": s.doc.get("source")}
            for n, s in got.items()
        ]
        await self._tx(
            tid,
            lambda c: record_once(
                c, tid, rid, sid, "shadow:inputs", "shadow.inputs_read", None, {"artifacts": summary}
            ),
        )
        return ReadStepResult(True, output_bytes=sum(s.byte_size for s in got.values()), tool_calls=len(got))

    # ------------------------------------------------------------------ COMPUTE
    async def _compute(self, b: Binding, forge: ForgeRegistry, sid: uuid.UUID) -> ReadStepResult:
        spec, tid, rid = b.spec, b.tenant_id, b.run_id
        stored = await self._tx(
            tid, lambda c: (
                get_artifact(c, tid, rid, CANDIDATE),
                {n: get_artifact(c, tid, rid, f"input.{n}") for n in INPUT_NAMES},
                _inputs_class(c, tid, rid),
            ),
        )  # fmt: skip
        if stored[0] is not None:
            return ReadStepResult(
                True, output_bytes=stored[0].byte_size, tool_calls=int(stored[0].doc.get("reads", 1))
            )
        inputs, derived = stored[1], stored[2]
        left, ledger = inputs["left"], inputs["ledger"]
        if left is None or ledger is None:
            return ReadStepResult(False, "INPUTS_MISSING")
        match = next((c for c in b.capabilities if c.capability_id == spec.match_cap.capability_id), None)
        if match is None:  # a StopIteration inside a coroutine would surface as RuntimeError
            return ReadStepResult(False, "CAPABILITY_NOT_BOUND")
        base: dict[str, Any] = {
            "kind": "shadow_candidate",
            "capability_id": str(match.capability_id),
            "capability_key": match.key,
            "capability_version": match.version,
            "connector_revision_id": str(match.connector_revision_id),
            "step_id": str(sid),
            "input_artifacts": {n: _hash(s) for n, s in inputs.items()},
        }
        reads = 0
        try:
            args = candidate_arguments(spec, left.doc["data"]["text"], ledger.doc["data"]["rows"])
            args_sha = sha256_of(args)
            reads = 1
            res = await forge.read(
                _ctx(b, sid),
                _call(spec.match_cap, args, spec),
                ReadAuthorization(RunMode.SHADOW, b.grants),
            )  # fmt: skip
            doc = {**base, "status": "COMPUTED", "args_sha256": args_sha, "truncated": res.truncated,
                   "result_sha256": res.data.get("result_sha256"), "result": dict(res.data)}  # fmt: skip
        except ShadowInputError as err:
            doc = {**base, "status": "FAILED", "code": err.code}
        except ForgeError as err:
            if _code(err) in ("POLICY_DENIED", "PRIVACY_BLOCKED"):
                raise
            doc = {**base, "status": "FAILED", "code": _code(err)}
        doc["reads"] = reads  # the reads that were made, charged as TOOL_CALLS
        saved = await self._tx(
            tid, lambda c: put_artifact(c, tid, rid, b.principal_id, CANDIDATE, "REPORT", doc, derived)
        )
        counts = (saved.doc.get("result") or {}).get("counts")
        await self._tx(
            tid,
            lambda c: record_once(
                c, tid, rid, sid, "shadow:candidate", "shadow.candidate_computed",
                saved.doc.get("code"),
                {"artifact_id": str(saved.artifact_id), "sha256": saved.sha256, "status": saved.doc["status"],
                 "counts": counts},
            ),
        )  # fmt: skip
        made = int(saved.doc.get("reads", reads))
        return ReadStepResult(True, output_bytes=saved.byte_size, tool_calls=made)

    # ------------------------------------------------------------------ COMPARE
    async def _compare(self, b: Binding, forge: ForgeRegistry, sid: uuid.UUID) -> ReadStepResult:
        spec, tid, rid = b.spec, b.tenant_id, b.run_id
        loaded, derived = await self._tx(
            tid,
            lambda c: (
                {
                    n: get_artifact(c, tid, rid, n)
                    for n in (*(f"input.{x}" for x in INPUT_NAMES), CANDIDATE, REPORT)
                },
                _inputs_class(c, tid, rid, CANDIDATE),
            ),
        )
        if loaded[REPORT] is not None:
            return _verdict(loaded[REPORT].doc["report"]["outcome"], loaded[REPORT].byte_size)  # type: ignore[union-attr]
        if any(loaded[f"input.{n}"] is None for n in INPUT_NAMES) or loaded[CANDIDATE] is None:
            return ReadStepResult(False, "INPUTS_MISSING")
        read = _replay(spec, loaded)
        writes = sum(1 for d in forge.descriptors(_ctx(b, sid)) if d.effect_class.value != "READ")
        report = await run_shadow(
            spec, read, self._clock, write_capabilities_registered=writes, read_errors=(ForgeError,)
        )
        body = report.to_dict()
        doc = {
            "kind": "shadow_comparison_report", "run_id": str(rid), "step_id": str(sid),
            "policy_version": b.policy.version, "contract_revision_id": str(b.contract_revision_id),
            "capabilities": [
                {"capability_id": str(c.capability_id), "key": c.key, "version": c.version,
                 "connector_revision_id": str(c.connector_revision_id)} for c in b.capabilities
            ],
            "input_artifacts": {n: _hash(loaded[f"input.{n}"]) for n in INPUT_NAMES},
            "candidate_artifact": _hash(loaded[CANDIDATE]),
            "report": body,
        }  # fmt: skip
        saved = await self._tx(
            tid, lambda c: put_artifact(c, tid, rid, b.principal_id, REPORT, "REPORT", doc, derived)
        )
        outcome = saved.doc["report"]["outcome"]
        reasons = ",".join(saved.doc["report"]["reason_codes"])
        await self._tx(
            tid,
            lambda c: record_once(
                c, tid, rid, sid, "shadow:compared", "shadow.compared", reasons or None,
                {"outcome": outcome, "artifact_id": str(saved.artifact_id), "sha256": saved.sha256,
                 "content_sha256": saved.doc["report"]["content_sha256"],
                 "compared_keys": saved.doc["report"]["compared_keys"],
                 "agreed_keys": saved.doc["report"]["agreed_keys"]},
            ),
        )  # fmt: skip
        return _verdict(outcome, saved.byte_size)


def _call(ref: CapabilityRef, arguments: dict[str, Any], spec: ShadowSpec) -> ReadCall:
    return ReadCall(ref.capability_id, ref.version, arguments, spec.max_rows)


def _verdict(outcome: str, size: int) -> ReadStepResult:
    """DISAGREEMENT is a finding of a finished comparison. INCONCLUSIVE is no verdict, so the run fails."""
    if outcome == Outcome.INCONCLUSIVE.value:
        return ReadStepResult(False, INCONCLUSIVE, size)
    return ReadStepResult(True, output_bytes=size)


def _code(err: ForgeError) -> str:
    code = getattr(err, "code", "FORGE_ERROR")
    return code if isinstance(code, str) and code else "FORGE_ERROR"


def _ctx(b: Binding, sid: uuid.UUID) -> TenantContext:
    return TenantContext(TenantId(b.tenant_id), PrincipalId(b.principal_id), f"deterministic:{sid}")


def _inputs_class(conn: Conn, tid: uuid.UUID, rid: uuid.UUID, *extra: str) -> str:
    """The strictest classification of the stored inputs (and of `extra` artifacts), at least CONFIDENTIAL. A
    derived artifact is never less sensitive than what it was computed from (B1-06). Nothing found gives
    RESTRICTED."""
    ids = [artifact_id(tid, rid, n) for n in (*(f"input.{x}" for x in INPUT_NAMES), *extra)]
    found = [
        r[0]
        for r in conn.execute(
            "SELECT sensitivity FROM artifacts WHERE tenant_id = %s AND id = ANY(%s)", (tid, ids)
        ).fetchall()
    ]
    return strictest("CONFIDENTIAL", *found) if found else "RESTRICTED"


def _classification(cap: BoundCapability) -> str:
    declared = cap.manifest.get("capability", {}).get("data_classification", "RESTRICTED")
    return str(declared) if isinstance(declared, str) else "RESTRICTED"


def _hash(s: Stored | None) -> dict[str, str] | None:
    return None if s is None else {"artifact_id": str(s.artifact_id), "sha256": s.sha256}


def _read_doc(
    name: str, cap: BoundCapability, res: ReadResult, sid: uuid.UUID, exact_fields: tuple[str, ...]
) -> dict[str, Any]:
    data = dict(res.data)
    return {
        "kind": "shadow_input", "name": name, "capability_id": str(cap.capability_id),
        "capability_key": cap.key, "capability_version": cap.version,
        "connector_revision_id": str(cap.connector_revision_id), "step_id": str(sid),
        "source": data.get("source") or (res.provenance[0] if res.provenance else None),
        "provenance": list(res.provenance), "resource_version": res.resource_version,
        "privacy": {"filter": "output", "exact_fields": sorted(exact_fields)},
        "truncated": res.truncated, "data_sha256": sha256_of(data), "data": data,
    }  # fmt: skip


def _replay(spec: ShadowSpec, loaded: dict[str, Stored | None]) -> Callable[[ReadCall], Any]:
    """Serve `run_shadow` from the stored inputs and the stored candidate, exactly as they were read."""
    by_path = {
        spec.baseline_file: "input.baseline",
        spec.left_file: "input.left",
        spec.right_snapshot_file: "input.snapshot",
    }
    candidate = loaded[CANDIDATE]
    assert candidate is not None  # noqa: S101

    async def read(call: ReadCall) -> ReadResult:
        if call.capability_id == spec.file_cap.capability_id:
            name = by_path.get(str(call.arguments.get("path")))
        elif call.capability_id == spec.query_cap.capability_id:
            same = call.arguments == {"query": spec.right_query, "params": dict(spec.right_query_params)}
            name = "input.ledger" if same else None
        elif call.capability_id == spec.match_cap.capability_id:
            if candidate.doc["status"] != "COMPUTED":
                raise ReplayedFailure(str(candidate.doc.get("code", "CANDIDATE_FAILED")))
            if sha256_of(dict(call.arguments)) != candidate.doc["args_sha256"]:
                raise ReplayedFailure("CANDIDATE_INPUT_DIFFERS")
            return ReadResult(candidate.doc["result"], None, bool(candidate.doc["truncated"]), ("compute",))
        else:
            name = None
        stored = loaded.get(name) if name else None
        if stored is None:
            raise ReplayedFailure("NOT_A_STORED_INPUT")
        d = stored.doc
        return ReadResult(
            d["data"], d.get("resource_version"), bool(d["truncated"]), tuple(d.get("provenance", ()))
        )

    return read


class DeterministicActivities:
    """`run.deterministic_plan` and `run.deterministic_explain`."""

    def __init__(self, dsn: str, explain: ShadowExplainActivities | None = None) -> None:
        self._dsn = dsn
        self._explain = explain

    async def _tx(self, tenant_id: str, work: Callable[[Conn, uuid.UUID], T]) -> T:
        tid = uuid.UUID(tenant_id)

        def run() -> T:
            with psycopg.connect(self._dsn) as conn, tenant_transaction(conn, tid):
                return work(conn, tid)

        return await asyncio.to_thread(run)

    @activity.defn(name=DETERMINISTIC_PLAN)
    async def plan(self, ref: RunRef) -> DeterministicReply:
        rid = uuid.UUID(ref.run_id)

        def work(conn: Conn, tid: uuid.UUID) -> DeterministicReply:
            row = run_db.load_run(conn, tid, rid, lock=True)
            graph, approval_policy = conn.execute(
                "SELECT rev.step_graph, rev.approval_policy FROM runs r JOIN contract_revisions rev"
                " ON rev.tenant_id = r.tenant_id AND rev.id = r.contract_revision_id"
                " WHERE r.tenant_id = %s AND r.id = %s",
                (tid, rid),
            ).fetchone()
            if not is_deterministic(graph):
                return DeterministicReply(row.snapshot(), "planner")
            if row.status in TERMINAL:
                return DeterministicReply(row.snapshot(), "deterministic")
            try:
                plan = parse_plan(graph)
                mixed = mixed_mode_reason(graph, approval_policy)
                if mixed:
                    raise PlanInvalid("DETERMINISTIC_PLAN_INVALID", f"{MIXED_MODE}: {mixed}")
            except PlanInvalid as exc:
                return DeterministicReply(
                    run_db.fail(conn, row, exc.code, "deterministic_plan_invalid").snapshot(), "deterministic"
                )
            if row.status is not RunStatus.PLANNING:
                return DeterministicReply(row.snapshot(), "deterministic", open_steps=1)
            created = False
            if row.current_plan_revision is None:
                _create_steps(conn, tid, rid, plan.explain)
                created = True
            elif not conn.execute(
                "SELECT 1 FROM steps WHERE tenant_id = %s AND run_id = %s AND plan_revision_no = %s"
                " AND expected_versions ? %s LIMIT 1",
                (tid, rid, row.current_plan_revision, ROLE_KEY),
            ).fetchone():
                failed = run_db.fail(conn, row, "DETERMINISTIC_PLAN_CONFLICT", "deterministic_plan_conflict")
                return DeterministicReply(failed.snapshot(), "deterministic")
            revision = row.current_plan_revision or 1
            open_steps = conn.execute(
                "SELECT count(*) FROM steps WHERE tenant_id = %s AND run_id = %s AND plan_revision_no = %s"
                " AND kind <> 'PLAN' AND state IN ('PENDING','ACTIVE')",
                (tid, rid, revision),
            ).fetchone()[0]
            explain = conn.execute(
                "SELECT id FROM steps WHERE tenant_id = %s AND run_id = %s AND plan_revision_no = %s"
                " AND kind = 'PLAN' AND expected_versions->>%s = %s AND state IN ('PENDING','ACTIVE')",
                (tid, rid, revision, ROLE_KEY, EXPLAIN),
            ).fetchone()
            return DeterministicReply(
                run_db.load_run(conn, tid, rid).snapshot(), "deterministic", created, int(open_steps),
                str(explain[0]) if explain else None,
            )  # fmt: skip

        return await self._tx(ref.tenant_id, work)

    @activity.defn(name=DETERMINISTIC_EXPLAIN)
    async def explain(self, ref: StepRef) -> RunSnapshot:
        """The optional AI explanation of the verified unmatched set. It never changes the outcome."""
        rid, sid = uuid.UUID(ref.run_id), uuid.UUID(ref.step_id)

        def begin(conn: Conn, tid: uuid.UUID) -> tuple[RunSnapshot, dict[str, Any] | None, uuid.UUID | None]:
            row = run_db.load_run(conn, tid, rid, lock=True)
            step = conn.execute(
                "SELECT state FROM steps WHERE tenant_id = %s AND run_id = %s AND id = %s FOR UPDATE",
                (tid, rid, sid),
            ).fetchone()
            if row.status is not RunStatus.PLANNING or step is None or step[0] not in ("PENDING", "ACTIVE"):
                return row.snapshot(), None, None
            if step[0] == "PENDING":
                if _try_reserve(conn, row, [("STEPS", 1), ("MODEL_CALLS", 1)], f"step:{sid}") is not None:
                    RunActivities._mark(conn, tid, sid, "FAILED")
                    return (
                        run_db.fail(conn, row, "BUDGET_EXHAUSTED", f"budget_exhausted:{sid}").snapshot(),
                        None,
                        None,
                    )
                RunActivities._mark(conn, tid, sid, "ACTIVE")
                run_db.append_event(
                    conn, tid, rid, row.control_revision, "step.started", {"kind": "PLAN"}, sid
                )
            report = get_artifact(conn, tid, rid, REPORT)
            principal = conn.execute(
                "SELECT requested_by FROM runs WHERE tenant_id = %s AND id = %s", (tid, rid)
            ).fetchone()[0]
            return row.snapshot(), (report.doc["report"] if report else {}), principal

        snap, report, principal = await self._tx(ref.tenant_id, begin)
        if report is None:
            return snap
        if self._explain is None:
            status, call_id = "EXPLANATION_UNAVAILABLE", None
        else:
            try:
                request = ExplainInput(
                    ref.tenant_id, ref.run_id, ref.step_id, f"explain:{sid}", report, str(principal)
                )
                out = await self._explain.run(request)
                status, call_id = out.status, out.model_call_id
            except Exception as exc:  # advisory step: an unavailable model never fails the run (B1-07)
                log.warning("explanation of run %s failed: %s", rid, type(exc).__name__)
                status, call_id = "EXPLANATION_UNAVAILABLE", None

        def finish(conn: Conn, tid: uuid.UUID) -> RunSnapshot:
            row = run_db.load_run(conn, tid, rid, lock=True)
            step = conn.execute(
                "SELECT state FROM steps WHERE tenant_id = %s AND id = %s FOR UPDATE", (tid, sid)
            ).fetchone()
            if step is None or step[0] != "ACTIVE":
                return row.snapshot()
            RunActivities._settle_plan(
                conn, tid, rid, sid, PlanOutcome(str(tid), str(rid), str(sid), status, False, call_id)
            )
            done = status in ("RECORDED", "NOTHING_TO_EXPLAIN")
            RunActivities._mark(
                conn, tid, sid, "DONE" if done else "SKIPPED"
            )  # never DONE for an unfinished step
            record_once(
                conn, tid, rid, sid, "shadow:explanation", "shadow.explanation", None if done else status,
                {"status": status, "model_call_id": call_id, "advisory": True, "changes_outcome": False},
            )  # fmt: skip
            return row.snapshot()

        return await self._tx(ref.tenant_id, finish)

    @activity.defn(name=DETERMINISTIC_SKIP_EXPLAIN)
    async def skip_explain(self, ref: StepRef) -> RunSnapshot:
        """The explanation activity failed after its retries. The advisory step ends SKIPPED with the reason
        and the run goes on to its verdict (B1-07). Runs once per step: a repeat finds the step closed."""
        rid, sid = uuid.UUID(ref.run_id), uuid.UUID(ref.step_id)

        def work(conn: Conn, tid: uuid.UUID) -> RunSnapshot:
            row = run_db.load_run(conn, tid, rid, lock=True)
            step = conn.execute(
                "SELECT state FROM steps WHERE tenant_id = %s AND run_id = %s AND id = %s FOR UPDATE",
                (tid, rid, sid),
            ).fetchone()
            if row.status is not RunStatus.PLANNING or step is None or step[0] not in ("PENDING", "ACTIVE"):
                return row.snapshot()
            status = "EXPLANATION_UNAVAILABLE"
            if step[0] == "ACTIVE":  # the reservation of the attempt is settled as unknown usage
                outcome = PlanOutcome(str(tid), str(rid), str(sid), status, False, None)
                RunActivities._settle_plan(conn, tid, rid, sid, outcome)
            RunActivities._mark(conn, tid, sid, "SKIPPED")
            record_once(
                conn, tid, rid, sid, "shadow:explanation", "shadow.explanation", status,
                {"status": status, "model_call_id": None, "advisory": True, "changes_outcome": False},
            )  # fmt: skip
            return run_db.load_run(conn, tid, rid).snapshot()

        return await self._tx(ref.tenant_id, work)


def _create_steps(conn: Conn, tid: uuid.UUID, rid: uuid.UUID, explain: bool) -> None:
    steps: list[tuple[str, str]] = [*_STEPS, (EXPLAIN, "PLAN")] if explain else list(_STEPS)
    plan = {
        "source": "deterministic_contract", "execution_mode": "deterministic",
        "steps": [{"step_no": n, "kind": k, "role": r} for n, (r, k) in enumerate(steps, start=1)],
    }  # fmt: skip
    digest = hashlib.sha256(_canonical(plan)).digest()
    conn.execute(
        "INSERT INTO plan_revisions (tenant_id, id, run_id, revision_no, goal_revision, plan, plan_hash,"
        " created_by_kind) SELECT tenant_id, %s, id, 1, goal_revision, %s, %s, 'PLANNER' FROM runs"
        " WHERE tenant_id = %s AND id = %s",
        (uuid.uuid4(), Jsonb(plan), digest, tid, rid),
    )
    conn.execute(
        "UPDATE runs SET current_plan_revision = 1, updated_at = now() WHERE tenant_id = %s AND id = %s",
        (tid, rid),
    )
    previous: uuid.UUID | None = None
    for number, (role, kind) in enumerate(steps, start=1):
        step_id = uuid.uuid4()
        conn.execute(
            "INSERT INTO steps (tenant_id, id, run_id, plan_revision_no, step_no, kind, state,"
            " expected_versions)"
            " VALUES (%s, %s, %s, 1, %s, %s, 'PENDING', %s)",
            (tid, step_id, rid, number, kind, Jsonb({ROLE_KEY: role})),
        )
        if previous is not None and role != EXPLAIN:
            conn.execute(
                "INSERT INTO step_dependencies (tenant_id, step_id, depends_on_step_id) VALUES (%s, %s, %s)",
                (tid, step_id, previous),
            )
        previous = step_id
    revision = run_db.load_run(conn, tid, rid).control_revision
    run_db.append_event(
        conn, tid, rid, revision, "run.plan_created",
        {"execution_mode": "deterministic", "steps": [r for r, _ in steps], "plan_hash": digest.hex()},
    )  # fmt: skip
    run_db.audit(conn, tid, rid, "run.deterministic_plan_created", None, {"plan_hash": digest.hex()})


def deterministic_activity_functions(a: DeterministicActivities) -> list[Callable[..., object]]:
    return [a.plan, a.explain, a.skip_explain]
