"""Context engine on the production schema with real Presidio (T18, T19, TASK-25).

Covers: bounded envelope metadata in `context_envelopes`, provenance and dependency revisions, sanitization
counters, retrieval decisions, superseded revisions never entering a new context, stale-context invalidation,
tenant isolation. Synthetic data only.
"""

import asyncio
import json
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from conftest import admin_exec

from relayforge.application.context import ContextEngine
from relayforge.domain.errors import NotFound
from relayforge.domain.ids import PrincipalId, TenantContext, TenantId
from relayforge.infrastructure.context import PgContextStore


def ctx_for(s) -> TenantContext:  # type: ignore[no-untyped-def]
    return TenantContext(TenantId(s.tenant), PrincipalId(s.maker), "req-int")


def build(store, privacy, s, **kw):  # type: ignore[no-untyped-def]
    async def go():  # type: ignore[no-untyped-def]
        ctx = ctx_for(s)
        sources = await store.load_sources(ctx, s.run, s.step)
        built = await ContextEngine(privacy).build(ctx, sources)
        return ctx, sources, built

    return asyncio.run(go())


def test_envelope_is_persisted_as_bounded_metadata(env, connect, privacy, scenario):
    s = scenario(entities=(("invoice", "DOC-1", "INTERNAL", {"amount": "50000.00", "currency": "INR", "note": "CANARY-NOTE"}),), mandatory=("DOC-1",))
    store = PgContextStore(connect)
    ctx, sources, built = build(store, privacy, s)
    env_id = asyncio.run(store.persist_envelope(ctx, built))
    row = admin_exec(env, "SELECT envelope_hash, estimated_input_tokens, input_tokens, input_tokens_state, token_budget, "
                          "selected_capability_ids, fact_revisions, composition, dependency_vector, notes, plan_revision_no, step_id "
                          "FROM context_envelopes WHERE id = %s", (env_id,))[0]
    assert bytes(row[0]) == built.envelope_hash
    assert row[1] == built.estimated_input_tokens > 0
    assert (row[2], row[3]) == (row[1], "ESTIMATED")  # an estimate, never labelled actual
    assert row[4] == 8192 and row[10] == 1 and row[11] == s.step
    assert row[5] == [str(s.capability)]
    assert row[6] == [{"entity_id": str(s.entities["DOC-1"]), "revision_no": 1, "provenance_ref": "C1"}]
    comp = row[7]
    assert set(comp["sections"]) == {"TRUSTED_INSTRUCTIONS", "TASK_STATE", "TOOL_SCHEMAS", "EVIDENCE", "HISTORY"}
    assert comp["budget_ledger"]["context_limit"] == 8192 and comp["estimator"] == "RF_UTF8_BYTES_DIV3_V1"
    assert comp["sanitization"]["minimize.fields_dropped"] == 1
    dep = {(e["dep_type"], e["revision_no"]) for e in row[8]["entries"]}
    assert {("ENTITY", 1), ("GOAL", 1), ("PLAN", 1), ("POLICY", 1), ("CAPABILITY", 1), ("CONTRACT", 1)} <= dep
    assert any(n["kind"] == "retrieval" and n["method"] == "explicit" for n in row[9])
    dumped = json.dumps(row[5:10], default=str)
    assert "CANARY-NOTE" not in dumped and "50000" not in dumped  # metadata only, no raw values or prompt text


def test_persisting_the_same_envelope_twice_returns_the_same_row(env, connect, privacy, scenario):
    s = scenario()
    store = PgContextStore(connect)
    ctx, _, built = build(store, privacy, s)
    a = asyncio.run(store.persist_envelope(ctx, built))
    _, _, built2 = build(store, privacy, s)
    b = asyncio.run(store.persist_envelope(ctx, built2))
    assert a == b
    assert admin_exec(env, "SELECT count(*) FROM context_envelopes WHERE run_id = %s", (s.run,))[0][0] == 1


def test_real_presidio_masks_pii_before_anything_is_built(env, connect, privacy, scenario):
    value = {"owner": "Contact jane.roe@example.test or call 202-555-0143", "currency": "INR", "amount": "10.50"}
    s = scenario(entities=(("invoice", "DOC-9", "INTERNAL", value),), allowlist={"invoice": ["owner", "currency", "amount"]})
    store = PgContextStore(connect)
    _, _, built = build(store, privacy, s)
    everything = " ".join(sec.text for sec in built.sections)
    assert "jane.roe@example.test" not in everything and "202-555-0143" not in everything
    assert '"amount":"10.5"' in everything or '"amount":"10.50"' in everything
    assert built.sanitization["privacy.EMAIL_ADDRESS"] >= 1
    assert any(n["kind"] == "sanitization" for n in built.notes)


def test_superseded_revision_never_enters_a_new_context(env, connect, privacy, scenario):
    s = scenario(mandatory=("DOC-1",))
    store = PgContextStore(connect)
    _, _, first = build(store, privacy, s)
    assert "50000.00" in " ".join(sec.text for sec in first.sections) or "50000" in " ".join(sec.text for sec in first.sections)
    eid = s.entities["DOC-1"]
    admin_exec(env, "UPDATE entity_revisions SET lifecycle = 'SUPERSEDED' WHERE entity_id = %s AND revision_no = 1", (eid,))
    admin_exec(env, "INSERT INTO entity_revisions (tenant_id, entity_id, revision_no, value, value_hash, provenance, verification_state, "
                    "lifecycle, supersedes_revision_no) VALUES (%s, %s, 2, %s::jsonb, %s, '{}', 'VERIFIED', 'CURRENT', 1)",
               (s.tenant, eid, json.dumps({"amount": "75000.00", "currency": "INR"}), b"\x07" * 32))
    admin_exec(env, "UPDATE entities SET current_revision_no = 2 WHERE id = %s", (eid,))
    _, _, second = build(store, privacy, s)
    text = " ".join(sec.text for sec in second.sections)
    assert "75000" in text and "50000" not in text
    assert second.envelope_hash != first.envelope_hash
    assert second.fact_revisions[0]["revision_no"] == 2


def test_retrieval_is_full_text_over_current_revisions_with_counts(env, connect, privacy, scenario):
    ents = tuple(("invoice", f"DOC-{i}", "INTERNAL", {"amount": "1.00", "currency": "INR", "status": "unmatched" if i < 3 else "matched"}) for i in range(5))
    s = scenario(entities=ents, allowlist={"invoice": ["amount", "currency", "status"]}, spec={"entities": {}, "retrieval_query": "unmatched"})
    store = PgContextStore(connect)
    _, sources, built = build(store, privacy, s)
    assert sorted(f.external_key for f in sources.facts) == ["DOC-0", "DOC-1", "DOC-2"]
    note = next(n for n in built.notes if n["kind"] == "retrieval")
    assert (note["method"], note["query"], note["shown"], note["total"], note["result"]) == ("fulltext", "unmatched", 3, 3, "results")


def test_retrieval_with_no_hit_is_marked_no_result_not_none_exist(env, connect, privacy, scenario):
    s = scenario(spec={"entities": {}, "retrieval_query": "zzzzzz"})
    store = PgContextStore(connect)
    _, _, built = build(store, privacy, s)
    note = next(n for n in built.notes if n["kind"] == "retrieval")
    assert note["result"] == "no_result" and note["shown"] == 0
    assert "\"shown\":0,\"total\":0" in next(sec for sec in built.sections if sec.kind == "EVIDENCE").text


def test_revoked_capability_is_omitted_and_counted(env, connect, privacy, scenario):
    s = scenario()
    admin_exec(env, "UPDATE dependency_versions SET state = 'REVOKED' WHERE dep_type = 'CAPABILITY' AND dep_id = %s", (s.capability,))
    store = PgContextStore(connect)
    _, _, built = build(store, privacy, s)
    assert built.allowed_capabilities == () and built.sanitization["capability.revoked_omitted"] == 1


def test_stale_context_is_detected_synchronously_and_invalidated(env, connect, privacy, scenario):
    s = scenario(mandatory=("DOC-1",))
    store = PgContextStore(connect)
    ctx, _, built = build(store, privacy, s)
    env_id = asyncio.run(store.persist_envelope(ctx, built))
    assert asyncio.run(store.check_stale(ctx, env_id)).stale is False
    assert admin_exec(env, "SELECT invalidated_at FROM context_envelopes WHERE id = %s", (env_id,))[0][0] is None

    admin_exec(env, "UPDATE dependency_versions SET current_revision_no = 2 WHERE dep_type = 'POLICY' AND dep_id = %s", (s.policy,))
    report = asyncio.run(store.check_stale(ctx, env_id))
    assert report.stale and report.changed == (f"POLICY:{s.policy}",)
    at, reason = admin_exec(env, "SELECT invalidated_at, invalidation_reason FROM context_envelopes WHERE id = %s", (env_id,))[0]
    assert at is not None and f"POLICY:{s.policy}" in reason
    assert asyncio.run(store.check_stale(ctx, env_id)).stale  # stays invalidated


@pytest.mark.parametrize(
    ("sql", "kind"),
    [
        ("UPDATE entities SET current_revision_no = 2 WHERE id = %(entity)s", "ENTITY"),
        ("UPDATE runs SET goal_revision = 2 WHERE id = %(run)s", "GOAL"),
        ("UPDATE runs SET current_plan_revision = 2 WHERE id = %(run)s", "PLAN"),
        ("UPDATE dependency_versions SET revocation_epoch = 2 WHERE dep_type = 'CONTRACT' AND dep_id = %(contract)s", "CONTRACT"),
    ],
)
def test_each_dependency_kind_invalidates(env, connect, privacy, scenario, sql, kind):
    s = scenario(mandatory=("DOC-1",))
    store = PgContextStore(connect)
    ctx, _, built = build(store, privacy, s)
    env_id = asyncio.run(store.persist_envelope(ctx, built))
    import psycopg

    with psycopg.connect(env.dsn["rf_admin"]) as c:
        if kind == "PLAN":  # a second plan revision must exist before the run can point at it
            c.execute("INSERT INTO plan_revisions (tenant_id, id, run_id, revision_no, goal_revision, plan, plan_hash, created_by_kind) "
                      "VALUES (%s, %s, %s, 2, 1, '{}', %s, 'PLANNER')", (s.tenant, uuid4(), s.run, b"\x01" * 32))
        if kind == "ENTITY":  # the new current revision must exist before the pointer can move
            c.execute("INSERT INTO entity_revisions (tenant_id, entity_id, revision_no, value, value_hash, provenance, verification_state, "
                      "lifecycle) VALUES (%s, %s, 2, '{}', %s, '{}', 'VERIFIED', 'CURRENT')", (s.tenant, s.entities["DOC-1"], b"\x02" * 32))
        c.execute(sql, {"entity": s.entities["DOC-1"], "run": s.run, "contract": s.contract})  # type: ignore[arg-type]
        c.commit()
    report = asyncio.run(store.check_stale(ctx, env_id))
    assert report.stale and any(x.startswith(kind) for x in report.changed)


def test_another_tenant_cannot_load_or_check_the_run(env, connect, privacy, scenario):
    a, b = scenario(), scenario()
    store = PgContextStore(connect)
    ctx_b = ctx_for(b)
    with pytest.raises(NotFound):
        asyncio.run(store.load_sources(ctx_b, a.run, a.step))
    ctx_a, _, built = build(store, privacy, a)
    env_id = asyncio.run(store.persist_envelope(ctx_a, built))
    with pytest.raises(NotFound):
        asyncio.run(store.check_stale(ctx_b, env_id))


def test_actual_tokens_are_recorded_only_when_asked(env, connect, privacy, scenario):
    s = scenario()
    store = PgContextStore(connect)
    ctx, _, built = build(store, privacy, s)
    env_id = asyncio.run(store.persist_envelope(ctx, built))
    assert admin_exec(env, "SELECT input_tokens_state FROM context_envelopes WHERE id = %s", (env_id,))[0][0] == "ESTIMATED"
    asyncio.run(store.record_actual_input_tokens(ctx, env_id, 1234))
    assert admin_exec(env, "SELECT input_tokens, input_tokens_state FROM context_envelopes WHERE id = %s", (env_id,))[0] == (1234, "ACTUAL")
    with pytest.raises(ValueError):
        asyncio.run(store.record_actual_input_tokens(ctx, env_id, -1))


def test_decimals_survive_the_database_round_trip_exactly(env, connect, privacy, scenario):
    s = scenario(entities=(("invoice", "DOC-D", "INTERNAL", '{"amount": 1234567890.123456789, "currency": "INR"}'),), mandatory=("DOC-D",))
    store = PgContextStore(connect)
    sources = asyncio.run(store.load_sources(ctx_for(s), s.run, s.step))
    assert isinstance(sources.facts[0].value["amount"], Decimal)
    _, _, built = build(store, privacy, s)
    assert "1234567890.123456789" in next(sec for sec in built.sections if sec.kind == "TASK_STATE").text
    assert isinstance(sources.facts[0].entity_id, UUID)
