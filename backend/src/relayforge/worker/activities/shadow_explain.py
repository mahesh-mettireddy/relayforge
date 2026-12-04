"""AI-assisted shadow explanation activity (TASK-55). Runs as rf_worker.

Pi gets only the verified unmatched set of a TASK-27 report, as advisory history in a context envelope built
by the existing pipeline (`PlannerActivities.plan`): privacy filter, token budget, dependency vector, stale
checks and the token reservation under `step:<step id>` all apply. The step is a step of the shadow run, so
the envelope uses that run's pinned contract, prompt and model profile, and its capability set is the
candidate list for the next capability.

The result is advisory evidence. It is stored as a REPORT artifact labelled advisory and never changes the
deterministic outcome of the report, which is returned unchanged. Without a provider key the gateway answers
MODEL_UNAVAILABLE and nothing is recorded. No explanation is ever made up.

The activity result carries IDs and codes only (REC-W-02). The explanation text stays in PostgreSQL.
"""

import asyncio
import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import psycopg
from temporalio import activity

from relayforge.application.context import ModelBudget
from relayforge.application.shadow.explain import (
    NOTHING_TO_EXPLAIN,
    SHADOW_NOT_VERIFIED,
    ShadowNotVerified,
    UnmatchedSet,
    explanation_of,
    verified_unmatched,
    with_unmatched,
)
from relayforge.domain.ids import PrincipalId, TenantContext, TenantId
from relayforge.domain.values import UsageState
from relayforge.infrastructure.db.tenant_context import tenant_transaction
from relayforge.infrastructure.shadow.store import artifact_id
from relayforge.worker.activities.planner import PlannerActivities

EXPLAIN_ACTIVITY = "shadow.explain_unmatched"
RECORDED = "RECORDED"
_CLASSES = frozenset({"PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED"})


@dataclass(frozen=True)
class ExplainInput:
    tenant_id: str
    run_id: str
    step_id: str
    request_id: str
    report: dict[str, Any]  # the TASK-27 report as returned by shadow.run_comparison
    principal_id: str | None = None
    trace_id: str | None = None


@dataclass(frozen=True)
class ExplainResult:
    """`deterministic_outcome` is the report's outcome, copied, never recomputed or changed here."""

    status: str  # RECORDED, NOTHING_TO_EXPLAIN, SHADOW_NOT_VERIFIED or the planner or gateway outcome code
    deterministic_outcome: str | None
    retryable: bool = False
    detail: tuple[str, ...] = ()
    artifact_id: str | None = None
    model_call_id: str | None = None
    envelope_id: str | None = None


def explanation_artifact_id(tenant: uuid.UUID, run: uuid.UUID, step: uuid.UUID) -> uuid.UUID:
    """One explanation artifact per step, whatever the number of attempts."""
    return artifact_id(tenant, run, f"explanation.{step}")


class ShadowExplainActivities:
    def __init__(self, dsn: str, planner: PlannerActivities, budget: ModelBudget) -> None:
        self._dsn = dsn
        self._planner = planner
        self._budget = budget

    @activity.defn(name=EXPLAIN_ACTIVITY)
    async def explain_unmatched(self, inp: ExplainInput) -> ExplainResult:
        return await self.run(inp)

    async def run(self, inp: ExplainInput) -> ExplainResult:
        ctx = TenantContext(
            TenantId(uuid.UUID(inp.tenant_id)),
            PrincipalId(uuid.UUID(inp.principal_id)) if inp.principal_id else None,
            inp.request_id,
            inp.trace_id,
        )
        try:
            unmatched = verified_unmatched(inp.report)
        except ShadowNotVerified as e:
            return ExplainResult(SHADOW_NOT_VERIFIED, None, detail=(str(e),))
        if not unmatched.items:
            return ExplainResult(NOTHING_TO_EXPLAIN, unmatched.outcome)
        run_id, step_id = uuid.UUID(inp.run_id), uuid.UUID(inp.step_id)
        recorded = await self._recorded(ctx, run_id, step_id)
        if recorded is not None:  # a retry after the explanation was stored: no second model call (B1-02)
            return ExplainResult(
                RECORDED, unmatched.outcome, artifact_id=recorded[0], model_call_id=recorded[1],
                envelope_id=recorded[2],
            )  # fmt: skip
        planned, model = await self._planner.plan(
            ctx, run_id, step_id, lambda s: with_unmatched(s, unmatched)
        )
        if model is not None:  # a call was made: settle the reservation now, unknown usage at the reserved
            u = model.usage
            known = u.input_state is UsageState.ACTUAL and u.output_state is UsageState.ACTUAL
            actual = (u.input_tokens or 0) + (u.output_tokens or 0) if known else None
            await self._budget.settle_tokens(ctx, run_id, f"step:{step_id}", actual)
        base = ExplainResult(
            planned.outcome,
            unmatched.outcome,
            planned.retryable,
            planned.detail,
            None,
            planned.model_call_id,
            planned.envelope_id,
        )
        if model is None or model.proposal is None or planned.proposal_id is None:
            return base  # MODEL_UNAVAILABLE and every other typed outcome: surfaced, nothing recorded
        text, next_capability = explanation_of(model.proposal)
        doc = {
            "kind": "shadow_explanation",
            "advisory": True,
            "changes_outcome": False,
            "report_content_sha256": unmatched.report_sha256,
            "deterministic_outcome": unmatched.outcome,
            "unmatched_listed": len(unmatched.items),
            "unmatched_total": unmatched.total,
            "proposal_kind": model.proposal.kind.value,
            "proposal_id": planned.proposal_id,
            "explanation": text,
            "next_capability": next_capability,
            "model_call_id": planned.model_call_id,
            "envelope_id": planned.envelope_id,
        }
        artifact_id = await self._record(ctx, run_id, step_id, unmatched, doc)
        return ExplainResult(
            RECORDED,
            unmatched.outcome,
            artifact_id=artifact_id,
            model_call_id=planned.model_call_id,
            envelope_id=planned.envelope_id,
        )

    async def _recorded(
        self, ctx: TenantContext, run_id: uuid.UUID, step_id: uuid.UUID
    ) -> tuple[str, str | None, str | None] | None:
        """(artifact id, model call id, envelope id) of the explanation of this step, if it was stored."""
        aid = explanation_artifact_id(ctx.tenant_id, run_id, step_id)

        def work() -> tuple[str, str | None, str | None] | None:
            with psycopg.connect(self._dsn) as conn, tenant_transaction(conn, ctx.tenant_id):
                row = conn.execute(
                    "SELECT b.content FROM artifacts a JOIN artifact_blobs b ON b.tenant_id = a.tenant_id"
                    " AND b.artifact_id = a.id WHERE a.tenant_id = %s AND a.id = %s AND a.state = 'ACTIVE'",
                    (ctx.tenant_id, aid),
                ).fetchone()
            if row is None:
                return None
            doc = json.loads(bytes(row[0]))
            return str(aid), doc.get("model_call_id"), doc.get("envelope_id")

        return await asyncio.to_thread(work)

    async def _record(
        self, ctx: TenantContext, run_id: uuid.UUID, step_id: uuid.UUID, unmatched: UnmatchedSet,
        doc: dict[str, Any],
    ) -> str:
        body = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()
        artifact_id = explanation_artifact_id(ctx.tenant_id, run_id, step_id)

        def work() -> None:
            with psycopg.connect(self._dsn) as conn, tenant_transaction(conn, ctx.tenant_id):
                row = conn.execute(  # the class of what was sent bounds what the answer can contain
                    "SELECT composition->>'destination_class' FROM context_envelopes "
                    "WHERE tenant_id = %s AND id = %s",
                    (ctx.tenant_id, uuid.UUID(str(doc["envelope_id"]))),
                ).fetchone()
                sensitivity = row[0] if row and row[0] in _CLASSES else "RESTRICTED"
                inserted = conn.execute(
                    "INSERT INTO artifacts (tenant_id, id, kind, content_type, byte_size, checksum_sha256, "
                    "sensitivity, storage_ref, retention_class, state, created_by, source_run_id, "
                    "original_name) VALUES (%s, %s, 'REPORT', 'application/json', %s, %s, %s, "
                    "%s, 'ret:artifact', 'ACTIVE', %s, %s, %s) ON CONFLICT (tenant_id, id) DO NOTHING "
                    "RETURNING id",
                    (
                        ctx.tenant_id, artifact_id, len(body), hashlib.sha256(body).digest(), sensitivity,
                        f"pg:{artifact_id}", ctx.principal_id, run_id,
                        f"shadow-explanation-{unmatched.report_sha256[:16]}.json",
                    ),
                ).fetchone()  # fmt: skip
                if inserted is None:
                    return  # a concurrent attempt stored it first
                conn.execute(
                    "INSERT INTO artifact_blobs (tenant_id, artifact_id, content) VALUES (%s, %s, %s)",
                    (ctx.tenant_id, artifact_id, body),
                )

        await asyncio.to_thread(work)
        return str(artifact_id)


def shadow_explain_activity_functions(a: ShadowExplainActivities) -> list[Callable[..., object]]:
    return [a.explain_unmatched]
