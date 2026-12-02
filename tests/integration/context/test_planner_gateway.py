"""Planner activity against the real Pi gateway process without a provider key (T04, T19, TASK-25).

The gateway is the real reasoning-worker build. It has no provider credential, so every call must end as a typed
MODEL_UNAVAILABLE with unknown usage. The tests assert that no proposal is ever fabricated and that nothing but
real data reaches the ledger. Synthetic data only.
"""

import asyncio

import pytest
from conftest import admin_exec, free_port
from temporalio.testing import ActivityEnvironment

from relayforge.application.ports.types import ModelFailure, ModelRequest, ModelResult
from relayforge.domain.ids import TenantContext
from relayforge.domain.values import Usage, UsageState
from relayforge.infrastructure.context import PgContextStore, PiGatewayClient
from relayforge.worker.activities.planner import PlannerActivities, PlannerInput, PlannerResult


class Spy:
    """Wraps a gateway, counts calls and can run a hook while the call is in flight."""

    def __init__(self, inner, hook=None):  # type: ignore[no-untyped-def]
        self.inner, self.hook, self.calls = inner, hook, 0

    async def propose(self, ctx: TenantContext, request: ModelRequest) -> ModelResult:
        self.calls += 1
        result = await self.inner.propose(ctx, request)
        if self.hook:
            self.hook()
        return result


def planner(connect, privacy, gw) -> PlannerActivities:  # type: ignore[no-untyped-def]
    return PlannerActivities(PgContextStore(connect), privacy, gw)


def inp(s) -> PlannerInput:  # type: ignore[no-untyped-def]
    return PlannerInput(str(s.tenant), str(s.run), str(s.step), "req-planner", str(s.maker))


def client(gateway, **kw) -> PiGatewayClient:  # type: ignore[no-untyped-def]
    return PiGatewayClient(gateway.url, kw.pop("secret", gateway.secret), **kw)


def model_calls(env, run):  # type: ignore[no-untyped-def]
    return admin_exec(env, "SELECT outcome, failure_code, input_tokens, input_tokens_state, output_tokens, output_tokens_state, "
                           "cost_amount, cost_state, reserved_tokens, context_envelope_id, latency_ms FROM model_calls "
                           "WHERE run_id = %s ORDER BY started_at", (run,))


def test_no_provider_key_gives_a_typed_model_unavailable_with_unknown_usage(env, connect, privacy, gateway, scenario):
    s = scenario(mandatory=("DOC-1",))
    result = asyncio.run(planner(connect, privacy, client(gateway)).run(inp(s)))
    assert isinstance(result, PlannerResult)
    assert (result.outcome, result.retryable) == ("MODEL_UNAVAILABLE", False)
    assert result.envelope_id and result.model_call_id
    (call,) = model_calls(env, s.run)
    outcome, code, tin, tin_state, tout, tout_state, cost, cost_state, reserved, env_id, latency = call
    assert (outcome, code) == ("FAILED", "MODEL_UNAVAILABLE")
    assert (tin, tin_state, tout, tout_state, cost, cost_state) == (None, "UNKNOWN", None, "UNKNOWN", None, "UNKNOWN")
    assert str(env_id) == result.envelope_id and latency >= 0
    est, state, actual = admin_exec(env, "SELECT estimated_input_tokens, input_tokens_state, input_tokens FROM context_envelopes WHERE id = %s",
                                    (env_id,))[0]
    assert reserved > est > 0
    assert (state, actual) == ("ESTIMATED", est)  # an estimate stays an estimate, nothing became actual
    assert admin_exec(env, "SELECT count(*) FROM action_proposals WHERE run_id = %s", (s.run,))[0][0] == 0
    assert admin_exec(env, "SELECT count(*) FROM plan_revisions WHERE run_id = %s AND revision_no > 1", (s.run,))[0][0] == 0


def test_repeated_planning_reuses_the_envelope_and_records_each_call(env, connect, privacy, gateway, scenario):
    s = scenario()
    p = planner(connect, privacy, client(gateway))
    a, b = asyncio.run(p.run(inp(s))), asyncio.run(p.run(inp(s)))
    assert a.envelope_id == b.envelope_id and a.model_call_id != b.model_call_id
    assert len(model_calls(env, s.run)) == 2


def test_a_wrong_signing_secret_is_a_typed_auth_failure(env, connect, privacy, gateway, scenario):
    s = scenario()
    bad = client(gateway, secret=b"x" * 24 + bytes(range(32)))
    result = asyncio.run(planner(connect, privacy, bad).run(inp(s)))
    assert (result.outcome, result.retryable) == ("SERVICE_AUTH_FAILED", False)
    assert model_calls(env, s.run)[0][1] == "SERVICE_AUTH_FAILED"


def test_an_unreachable_gateway_is_a_retryable_typed_failure(env, connect, privacy, gateway, scenario):
    s = scenario()
    dead = PiGatewayClient(f"http://127.0.0.1:{free_port()}", gateway.secret, timeout_seconds=2)
    result = asyncio.run(planner(connect, privacy, dead).run(inp(s)))
    assert (result.outcome, result.retryable) == ("GATEWAY_UNREACHABLE", True)
    row = model_calls(env, s.run)[0]
    assert (row[0], row[3], row[5], row[7]) == ("FAILED", "UNKNOWN", "UNKNOWN", "UNKNOWN")


def test_privacy_block_stops_before_any_envelope_or_gateway_call(env, connect, privacy, gateway, scenario):
    # A mapping key that is PII blocks the payload (SEC-34): fail closed, the gateway is never called.
    s = scenario(entities=(("invoice", "DOC-P", "INTERNAL", {"owner@example.test": "x", "currency": "INR"}),),
                 allowlist={"invoice": ["owner@example.test", "currency"]})
    spy = Spy(client(gateway))
    result = asyncio.run(planner(connect, privacy, spy).run(inp(s)))
    assert result.outcome == "PRIVACY_BLOCKED" and spy.calls == 0
    assert admin_exec(env, "SELECT count(*) FROM context_envelopes WHERE run_id = %s", (s.run,))[0][0] == 0
    assert model_calls(env, s.run) == []


def test_mandatory_context_that_does_not_fit_is_reported_by_identity(env, connect, privacy, gateway, scenario):
    big = tuple(("invoice", f"DOC-{i}", "INTERNAL", {"amount": "9" * 900, "currency": "INR"}) for i in range(15))
    s = scenario(limit=4096, entities=big, mandatory=tuple(f"DOC-{i}" for i in range(15)))
    spy = Spy(client(gateway))
    result = asyncio.run(planner(connect, privacy, spy).run(inp(s)))
    assert result.outcome == "CONTEXT_BUDGET_EXCEEDED" and spy.calls == 0
    assert any(d.startswith("entity:") for d in result.detail)
    assert model_calls(env, s.run) == []


def test_missing_mandatory_entity_is_context_incomplete(env, connect, privacy, gateway, scenario):
    s = scenario(entities=(("invoice", "DOC-H", "RESTRICTED", {"amount": "1", "currency": "INR"}),), mandatory=("DOC-H",))
    spy = Spy(client(gateway))
    result = asyncio.run(planner(connect, privacy, spy).run(inp(s)))
    assert result.outcome == "CONTEXT_INCOMPLETE" and spy.calls == 0
    assert result.detail == (f"entity:{s.entities['DOC-H']}",)


def test_a_change_during_the_call_makes_the_context_stale(env, connect, privacy, gateway, scenario):
    s = scenario(mandatory=("DOC-1",))

    def bump() -> None:
        admin_exec(env, "UPDATE runs SET goal_revision = 2 WHERE id = %s", (s.run,))

    spy = Spy(client(gateway), hook=bump)
    result = asyncio.run(planner(connect, privacy, spy).run(inp(s)))
    assert result.outcome == "CONTEXT_STALE" and result.retryable and result.detail == (f"GOAL:{s.run}",)
    at, reason = admin_exec(env, "SELECT invalidated_at, invalidation_reason FROM context_envelopes WHERE id = %s", (result.envelope_id,))[0]
    assert at is not None and "GOAL" in reason
    assert len(model_calls(env, s.run)) == 1  # the call is still on the ledger


class ProviderReportedUsage:
    """Accounting path only: a gateway answer that carries provider-reported input tokens. It exercises how a
    real report is stored. It is not a model, and no proposal is produced."""

    async def propose(self, ctx: TenantContext, request: ModelRequest) -> ModelResult:
        usage = Usage(1234, UsageState.ACTUAL, None, UsageState.UNKNOWN, None, None, UsageState.UNKNOWN)
        return ModelResult(usage=usage, failure=ModelFailure("PROVIDER_ERROR", True))


def test_actual_usage_is_recorded_only_from_a_provider_report(env, connect, privacy, scenario):
    s = scenario()
    result = asyncio.run(planner(connect, privacy, ProviderReportedUsage()).run(inp(s)))
    assert result.outcome == "PROVIDER_ERROR"
    call = model_calls(env, s.run)[0]
    assert (call[2], call[3], call[4], call[5]) == (1234, "ACTUAL", None, "UNKNOWN")
    assert admin_exec(env, "SELECT input_tokens, input_tokens_state FROM context_envelopes WHERE id = %s", (result.envelope_id,))[0] == (1234, "ACTUAL")


def test_temporal_activity_wiring_runs_the_same_code(env, connect, privacy, gateway, scenario):
    s = scenario()
    acts = planner(connect, privacy, client(gateway))
    out = asyncio.run(ActivityEnvironment().run(acts.plan_next, inp(s)))
    assert out.outcome == "MODEL_UNAVAILABLE"
    assert acts.plan_next.__temporal_activity_definition.name == "planner.plan_next"  # type: ignore[attr-defined]


def test_the_envelope_sent_to_the_gateway_is_sanitized_and_has_no_raw_values(env, connect, privacy, gateway, scenario):
    value = {"owner": "Reach jane.roe@example.test", "amount": "10.00", "currency": "INR"}
    s = scenario(entities=(("invoice", "DOC-S", "INTERNAL", value),), allowlist={"invoice": ["owner", "amount", "currency"]}, mandatory=("DOC-S",))
    sent: list[dict] = []

    class Capture:
        async def propose(self, ctx, request):  # type: ignore[no-untyped-def]
            sent.append(dict(request.envelope))
            return await client(gateway).propose(ctx, request)

    result = asyncio.run(planner(connect, privacy, Capture()).run(inp(s)))
    assert result.outcome == "MODEL_UNAVAILABLE"
    doc = sent[0]
    text = " ".join(sec["text"] for sec in doc["context"]["sections"])
    assert "jane.roe@example.test" not in text and "10.00" in text.replace("10.0", "10.00")
    assert doc["schema_id"] == "relayforge.proposal" and doc["correlation"]["step_id"] == str(s.step)
    assert [x["untrusted"] for x in doc["context"]["sections"]] == [False, True, False, True, True]
    assert doc["budget"]["max_input_tokens"] > 0
    with pytest.raises(AttributeError):
        _ = result.proposal  # type: ignore[attr-defined]
