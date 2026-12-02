"""PostgreSQL implementation of the ContextStore (PORT-05 persistence, DATA-T56, DATA-T29).

Runs as rf_worker. Stage 1 and 2 of the pipeline read authoritative state only: the run and its step, the
pinned contract revision with its model profile and prompt, the current verified entity revisions, the
capability set minus per-run revocations, and the dependency versions. Stage 3 is enforced here by reading
only `entities.current_revision_no` rows in lifecycle CURRENT. Nothing is read from a cache.

Step definition (`steps.expected_versions`, jsonb), all keys optional:
  entities:            {"<entity_id>": <expected revision>}  explicit candidates
  mandatory_entities:  ["<entity_id>", ...]                  stage 10 checks these by identity
  retrieval_query:     "text"                       PostgreSQL full-text search over current revisions
  capability_ids:      ["<capability_id>", ...]     restrict the capability set to those relevant here
Contract (`contract_revisions.step_graph`, jsonb): `context.field_allowlist` maps entity type to the fields a
step may see (default deny) and `context.constraints` lists constraint statements for the task block.
Receipt history and advisory summaries are not produced yet (TASK-33, TASK-34), so no history is loaded.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from relayforge.application.context.errors import ContextBuildError
from relayforge.application.context.model import (
    BuiltContext,
    CapabilitySource,
    ContextSources,
    DependencyRef,
    FactSource,
    ModelProfileInfo,
    RetrievalDecision,
)
from relayforge.application.context.ports import StaleReport
from relayforge.application.ports.types import ModelResult
from relayforge.domain.errors import NotFound
from relayforge.domain.ids import TenantContext

ConnectionFactory = Callable[[], AbstractAsyncContextManager["AsyncConnection[Any]"]]

RETRIEVAL_CAP = 20
_ENTITY_SELECT = (
    "SELECT e.id, e.entity_type, e.external_key, e.current_revision_no, e.classification, er.value::text, "
    "er.value_hash, er.provenance->>'locator' FROM entities e JOIN entity_revisions er "
    "ON er.tenant_id = e.tenant_id AND er.entity_id = e.id AND er.revision_no = e.current_revision_no "
    "WHERE e.tenant_id = %s AND NOT e.tombstoned AND er.lifecycle = 'CURRENT' "
    "AND er.verification_state = 'VERIFIED' "
)

_ENTITY_COUNT = (
    "SELECT count(*) FROM entities e JOIN entity_revisions er "
    "ON er.tenant_id = e.tenant_id AND er.entity_id = e.id AND er.revision_no = e.current_revision_no "
    "WHERE e.tenant_id = %s AND NOT e.tombstoned AND er.lifecycle = 'CURRENT' "
    "AND er.verification_state = 'VERIFIED' "
)


def _loads(text: str) -> dict[str, Any]:
    value = json.loads(text, parse_float=Decimal)
    if not isinstance(value, dict):
        raise ContextBuildError("entity value is not an object")
    return value


class PgContextStore:
    def __init__(self, connect: ConnectionFactory) -> None:
        self._connect = connect

    @asynccontextmanager
    async def _tx(self, ctx: TenantContext) -> Any:
        async with self._connect() as conn:
            if conn.autocommit:
                raise RuntimeError("repositories must not run in autocommit mode")
            async with conn.transaction():
                await conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(ctx.tenant_id),))
                yield conn

    # ------------------------------------------------------------------ stages 1 and 2
    async def load_sources(self, ctx: TenantContext, run_id: UUID, step_id: UUID) -> ContextSources:
        t = ctx.tenant_id
        async with self._tx(ctx) as conn:
            cur = await conn.execute(
                "SELECT r.control_revision, r.goal, r.goal_revision, r.contract_revision_id, "
                "s.plan_revision_no, "
                "s.expected_versions FROM runs r JOIN steps s ON s.tenant_id = r.tenant_id AND "
                "s.run_id = r.id "
                "WHERE r.tenant_id = %s AND r.id = %s AND s.id = %s",
                (t, run_id, step_id),
            )
            row = await cur.fetchone()
            if row is None:
                raise NotFound("run or step not found")
            control_rev, goal, goal_rev, cr_id, plan_no, spec = row
            spec = spec or {}

            cur = await conn.execute(
                "SELECT contract_id, prompt_version_id, model_profile_id, policy_version_id, "
                "privacy_version_id, "
                "step_graph FROM contract_revisions WHERE tenant_id = %s AND id = %s",
                (t, cr_id),
            )
            cr = await cur.fetchone()
            if cr is None:
                raise NotFound("contract revision not found")
            contract_id, prompt_id, profile_id, policy_id, privacy_id, step_graph = cr
            graph_ctx = (step_graph or {}).get("context", {}) if isinstance(step_graph, dict) else {}

            cur = await conn.execute(
                "SELECT lifecycle, fingerprint, context_limit_tokens, max_output_tokens, tokenizer_strategy, "
                "allowed_destination_class FROM model_profiles WHERE tenant_id = %s AND id = %s",
                (t, profile_id),
            )
            mp = await cur.fetchone()
            if mp is None or mp[0] != "APPROVED":
                raise ContextBuildError("the pinned model profile is missing or not APPROVED")
            profile = ModelProfileInfo(profile_id, bytes(mp[1]), mp[2], mp[3], mp[4], mp[5])

            cur = await conn.execute(
                "SELECT pv.lifecycle, b.content FROM prompt_versions pv JOIN artifact_blobs b "
                "ON b.tenant_id = pv.tenant_id AND b.artifact_id = pv.template_ref "
                "WHERE pv.tenant_id = %s AND pv.id = %s",
                (t, prompt_id),
            )
            pv = await cur.fetchone()
            if pv is None or pv[0] != "APPROVED":
                raise ContextBuildError("the pinned prompt version is missing or not APPROVED")
            instructions = bytes(pv[1]).decode("utf-8")

            counters: dict[str, int] = {}
            cur = await conn.execute(
                "SELECT c.id, c.capability_key, c.capability_version, c.descriptor, c.descriptor_hash "
                "FROM contract_revision_capabilities crc JOIN capabilities c "
                "ON c.tenant_id = crc.tenant_id AND c.id = crc.capability_id "
                "WHERE crc.tenant_id = %s AND crc.contract_revision_id = %s",
                (t, cr_id),
            )
            cap_rows = await cur.fetchall()
            cur = await conn.execute(
                "SELECT capability_id FROM run_capability_revocations WHERE tenant_id = %s AND run_id = %s",
                (t, run_id),
            )
            revoked = {r[0] for r in await cur.fetchall()}
            relevant = {UUID(x) for x in spec.get("capability_ids", [])} or None
            caps: list[CapabilitySource] = []
            for cid, key, ver, desc, dhash in cap_rows:
                if cid in revoked:
                    counters["capability.revoked_omitted"] = counters.get("capability.revoked_omitted", 0) + 1
                elif relevant is not None and cid not in relevant:
                    counters["capability.not_relevant_omitted"] = (
                        counters.get("capability.not_relevant_omitted", 0) + 1
                    )
                else:
                    caps.append(CapabilitySource(cid, key, ver, desc, bytes(dhash)))

            dep_ids = [
                contract_id, cr_id, prompt_id, profile_id, policy_id, privacy_id, t,
                *( [ctx.principal_id] if ctx.principal_id else []),
                *(c.capability_id for c in caps),
            ]  # fmt: skip
            cur = await conn.execute(
                "SELECT dep_type, dep_id, current_revision_no, revocation_epoch, state FROM "
                "dependency_versions "
                "WHERE tenant_id = %s AND dep_id = ANY(%s::uuid[]) ORDER BY dep_type, dep_id",
                (t, dep_ids),
            )
            deps: list[DependencyRef] = []
            for dep_type, dep_id, rev, epoch, state in await cur.fetchall():
                if state == "REVOKED":
                    if dep_type == "CAPABILITY":
                        caps = [c for c in caps if c.capability_id != dep_id]
                        counters["capability.revoked_omitted"] = (
                            counters.get("capability.revoked_omitted", 0) + 1
                        )
                        continue
                    raise ContextBuildError(f"dependency {dep_type} is revoked")
                deps.append(DependencyRef(dep_type, str(dep_id), rev, epoch))

            explicit = [UUID(k) for k in (spec.get("entities") or {})]
            facts: list[FactSource] = []
            retrieval: list[RetrievalDecision] = []
            mandatory = frozenset(UUID(x) for x in spec.get("mandatory_entities", []))
            if explicit:
                cur = await conn.execute(_ENTITY_SELECT + "AND e.id = ANY(%s::uuid[])", (t, explicit))
                facts += [self._fact(r) for r in await cur.fetchall()]
                retrieval.append(RetrievalDecision("explicit", None, len(facts), len(explicit)))
            query = spec.get("retrieval_query")
            if isinstance(query, str) and query.strip():
                cur = await conn.execute(
                    _ENTITY_SELECT + "AND NOT e.id = ANY(%s::uuid[]) "
                    "AND to_tsvector('simple', er.value::text) @@ plainto_tsquery('simple', %s) "
                    "ORDER BY ts_rank(to_tsvector('simple', er.value::text), "
                    "plainto_tsquery('simple', %s)) DESC, "
                    "e.entity_type, e.external_key, e.id LIMIT %s",
                    (t, explicit, query, query, RETRIEVAL_CAP),
                )
                found = [self._fact(r) for r in await cur.fetchall()]
                cur = await conn.execute(
                    _ENTITY_COUNT + "AND NOT e.id = ANY(%s::uuid[]) "
                    "AND to_tsvector('simple', er.value::text) @@ plainto_tsquery('simple', %s)",
                    (t, explicit, query),
                )
                total_row = await cur.fetchone()
                total = int(total_row[0]) if total_row else 0
                retrieval.append(
                    RetrievalDecision("fulltext", query, len(found), total, f"capped at {RETRIEVAL_CAP}")
                )
                facts += found

        raw_allow = graph_ctx.get("field_allowlist", {}) if isinstance(graph_ctx, dict) else {}
        allow = {str(k): tuple(str(f) for f in v) for k, v in raw_allow.items() if isinstance(v, list)}
        constraints = (
            [str(c) for c in graph_ctx.get("constraints", [])] if isinstance(graph_ctx, dict) else []
        )
        constraints.append(f"policy_version={policy_id}")
        return ContextSources(
            tenant_id=t, run_id=run_id, step_id=step_id, run_control_revision=control_rev, goal=goal,
            goal_revision=goal_rev, plan_revision_no=plan_no, prompt_version_id=prompt_id,
            instructions=instructions,
            profile=profile, facts=facts, capabilities=caps, dependencies=deps,
            current_entity_revisions={f.entity_id: f.revision_no for f in facts}, constraints=constraints,
            field_allowlist=allow, mandatory_entity_ids=mandatory, retrieval=retrieval, pre_omitted=counters,
        )  # fmt: skip

    @staticmethod
    def _fact(r: Sequence[Any]) -> FactSource:
        eid, etype, key, rev, cls, text, vhash, locator = r
        return FactSource(
            entity_id=eid, entity_type=etype, external_key=key, revision_no=rev, classification=cls,
            value=_loads(text), value_hash=bytes(vhash), locator=locator or f"{etype}:{key}"
        )  # fmt: skip

    # ------------------------------------------------------------------ persistence
    async def persist_envelope(self, ctx: TenantContext, built: BuiltContext) -> UUID:
        new_id = uuid4()
        async with self._tx(ctx) as conn:
            cur = await conn.execute(
                "INSERT INTO context_envelopes (tenant_id, id, run_id, step_id, plan_revision_no, "
                "envelope_hash, "
                "dependency_vector, dependency_vector_hash, composition, fact_revisions, "
                "selected_capability_ids, "
                "notes, token_budget, estimated_input_tokens, input_tokens, input_tokens_state) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'ESTIMATED') "
                "ON CONFLICT (tenant_id, run_id, envelope_hash) DO NOTHING RETURNING id",
                (
                    ctx.tenant_id, new_id, built.run_id, built.step_id, built.plan_revision_no,
                    built.envelope_hash, Jsonb(dict(built.dependency_vector)), built.dependency_vector_hash,
                    Jsonb(dict(built.composition)), Jsonb(list(built.fact_revisions)),
                    Jsonb(list(built.selected_capability_ids)), Jsonb(list(built.notes)), built.token_budget,
                    built.estimated_input_tokens, built.estimated_input_tokens,
                ),
            )  # fmt: skip
            row = await cur.fetchone()
            if row is not None:
                return UUID(str(row[0]))
            cur = await conn.execute(
                "SELECT id FROM context_envelopes WHERE tenant_id = %s AND run_id = %s AND "
                "envelope_hash = %s",
                (ctx.tenant_id, built.run_id, built.envelope_hash),
            )
            existing = await cur.fetchone()
            if existing is None:
                raise ContextBuildError("envelope row vanished after conflict")
            return UUID(str(existing[0]))

    async def record_actual_input_tokens(self, ctx: TenantContext, envelope_id: UUID, tokens: int) -> None:
        if tokens < 0:
            raise ValueError("token count must not be negative")
        async with self._tx(ctx) as conn:
            cur = await conn.execute(
                "UPDATE context_envelopes SET input_tokens = %s, input_tokens_state = 'ACTUAL' "
                "WHERE tenant_id = %s AND id = %s",
                (tokens, ctx.tenant_id, envelope_id),
            )
            if cur.rowcount != 1:
                raise NotFound("envelope not found")

    async def record_model_call(
        self,
        ctx: TenantContext,
        built: BuiltContext,
        envelope_id: UUID,
        result: ModelResult,
        *,
        started_at: datetime,
        finished_at: datetime,
    ) -> UUID:
        u = result.usage
        call_id = uuid4()
        latency = max(0, int((finished_at - started_at).total_seconds() * 1000))
        async with self._tx(ctx) as conn:
            await conn.execute(
                "INSERT INTO model_calls (tenant_id, id, run_id, step_id, model_profile_id, "
                "context_envelope_id, "
                "envelope_hash, dependency_vector_hash, outcome, failure_code, input_tokens, "
                "input_tokens_state, "
                "output_tokens, output_tokens_state, cost_amount, cost_currency, cost_state, "
                "reserved_tokens, "
                "latency_ms, started_at, finished_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    ctx.tenant_id, call_id, built.run_id, built.step_id, built.profile.profile_id,
                    envelope_id,
                    built.envelope_hash, built.dependency_vector_hash,
                    "PROPOSAL" if result.proposal is not None else "FAILED",
                    result.failure.code if result.failure else None,
                    u.input_tokens, u.input_state.value, u.output_tokens, u.output_state.value,
                    u.cost, u.cost_currency, u.cost_state.value,
                    built.estimated_input_tokens + built.max_output_tokens, latency, started_at, finished_at,
                ),
            )  # fmt: skip
        return call_id

    # ------------------------------------------------------------------ stale-context invalidation
    async def check_stale(self, ctx: TenantContext, envelope_id: UUID) -> StaleReport:
        t = ctx.tenant_id
        async with self._tx(ctx) as conn:
            cur = await conn.execute(
                "SELECT run_id, dependency_vector, invalidated_at, invalidation_reason FROM "
                "context_envelopes "
                "WHERE tenant_id = %s AND id = %s FOR UPDATE",
                (t, envelope_id),
            )
            row = await cur.fetchone()
            if row is None:
                raise NotFound("envelope not found")
            run_id, vector, invalidated_at, reason = row
            if invalidated_at is not None:
                return StaleReport(True, tuple((reason or "").removeprefix("changed: ").split(",")))
            epoch = int(vector.get("revocation_epoch", 1))
            changed: list[str] = []
            cur = await conn.execute(
                "SELECT goal_revision, current_plan_revision FROM runs WHERE tenant_id = %s AND id = %s",
                (t, run_id),
            )
            run = await cur.fetchone()
            for e in vector["entries"]:
                kind, dep_id, rev = e["dep_type"], e["dep_id"], int(e["revision_no"])
                if kind == "GOAL":
                    now_rev: int | None = run[0] if run else None
                elif kind == "PLAN":
                    now_rev = (run[1] if run[1] is not None else rev) if run else None
                elif kind == "ENTITY":
                    cur = await conn.execute(
                        "SELECT current_revision_no FROM entities WHERE tenant_id = %s AND id = %s "
                        "AND NOT tombstoned",
                        (t, UUID(dep_id)),
                    )
                    r = await cur.fetchone()
                    now_rev = r[0] if r else None
                else:
                    cur = await conn.execute(
                        "SELECT current_revision_no, revocation_epoch, state FROM dependency_versions "
                        "WHERE tenant_id = %s AND dep_type = %s AND dep_id = %s",
                        (t, kind, UUID(dep_id)),
                    )
                    r = await cur.fetchone()
                    now_rev = r[0] if r and r[2] == "CURRENT" and r[1] <= epoch else None
                if now_rev != rev:
                    changed.append(f"{kind}:{dep_id}")
            if not changed:
                return StaleReport(False, ())
            await conn.execute(
                "UPDATE context_envelopes SET invalidated_at = now(), invalidation_reason = %s "
                "WHERE tenant_id = %s AND id = %s AND invalidated_at IS NULL",
                (("changed: " + ",".join(changed))[:500], t, envelope_id),
            )
            return StaleReport(True, tuple(changed))
