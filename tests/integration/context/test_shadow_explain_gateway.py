"""AI-assisted shadow explanation (TASK-55) on real PostgreSQL, real Presidio and the real gateway process.

Without a provider key the result is MODEL_UNAVAILABLE and nothing is recorded. The provider-independent part,
privacy filtering of the unmatched set, the reservation and settlement, and the advisory record that never
changes the deterministic outcome, is exercised with a stand-in for the parsed gateway answer. That stand-in
is test code, not a model, and proves nothing about a provider. Synthetic data only.
"""

import asyncio
import json
import uuid
from datetime import UTC, datetime

from conftest import admin_exec
from test_planner_gateway import Spy, client, model_calls

from relayforge.application.ports.types import ModelRequest, ModelResult
from relayforge.application.shadow.model import Disagreement, Outcome, ShadowReport, SnapshotCheck, Timing
from relayforge.domain.ids import TenantContext
from relayforge.domain.proposal import ProposeAction
from relayforge.domain.values import Usage, UsageState
from relayforge.infrastructure.context import PgContextStore
from relayforge.worker.activities.model_budget import PgModelBudget
from relayforge.worker.activities.planner import PlannerActivities
from relayforge.worker.activities.shadow_explain import ExplainInput, ShadowExplainActivities

EMAIL = "pat.doe@example.test"


def report(outcome: Outcome = Outcome.DISAGREEMENT) -> dict:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    snap = SnapshotCheck("a" * 64, "b" * 64, "a" * 64, "b" * 64, "c" * 64, "c" * 64, True)
    rows = (
        Disagreement("TR-1001", "KEY_ONLY_IN_BASELINE", "unmatched", "matched", {"counterparty": f"contact {EMAIL}"}),
        Disagreement("TR-1002", "DIFFERENCE_DIFFERS", "amount_mismatch", "amount_mismatch", {"difference": "12.50"}),
    )
    return ShadowReport(outcome, (), snap, {"unmatched": 2}, {"unmatched": 1}, "d" * 64, 2, 0, rows, 0, Timing(now, now)).to_dict()


def explainer(env, connect, privacy, gw) -> ShadowExplainActivities:  # type: ignore[no-untyped-def]
    budget = PgModelBudget(connect.dsn)
    planner = PlannerActivities(PgContextStore(connect), privacy, gw, budget=budget)
    return ShadowExplainActivities(connect.dsn, planner, budget)


def inp(s, doc: dict) -> ExplainInput:  # type: ignore[no-untyped-def]
    return ExplainInput(str(s.tenant), str(s.run), str(s.step), "req-explain", doc, str(s.maker))


def artifacts(env, run):  # type: ignore[no-untyped-def]
    return admin_exec(env, "SELECT a.kind, a.sensitivity, b.content FROM artifacts a JOIN artifact_blobs b "
                           "ON b.tenant_id = a.tenant_id AND b.artifact_id = a.id WHERE a.source_run_id = %s", (run,))  # fmt: skip


def test_without_a_key_the_explanation_is_model_unavailable_and_nothing_is_recorded(env, connect, privacy, gateway, scenario):
    s = scenario()
    doc = report()
    before = json.dumps(doc, sort_keys=True)
    out = asyncio.run(explainer(env, connect, privacy, client(gateway)).run(inp(s, doc)))
    assert (out.status, out.deterministic_outcome, out.artifact_id) == ("MODEL_UNAVAILABLE", "DISAGREEMENT", None)
    assert json.dumps(doc, sort_keys=True) == before  # the deterministic report is untouched
    assert artifacts(env, s.run) == []
    reserved = model_calls(env, s.run)[0][8]
    row = admin_exec(env, "SELECT state, charged, unknown_usage FROM budget_reservations WHERE run_id = %s AND kind = 'TOKENS'", (s.run,))
    assert [(st, int(c), u) for st, c, u in row] == [("SETTLED", reserved, True)]  # unknown usage is never free


def test_an_unverified_report_makes_no_call(env, connect, privacy, gateway, scenario):
    s = scenario()
    spy = Spy(client(gateway))
    out = asyncio.run(explainer(env, connect, privacy, spy).run(inp(s, report(Outcome.INCONCLUSIVE))))
    assert (out.status, out.detail, out.deterministic_outcome) == ("SHADOW_NOT_VERIFIED", ("REPORT_INCONCLUSIVE",), None)
    assert spy.calls == 0 and model_calls(env, s.run) == []


class ParsedAction:
    """Stands in for the gateway client after strict parsing. Captures the envelope that would be sent."""

    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def propose(self, ctx: TenantContext, request: ModelRequest) -> ModelResult:
        self.sent.append(dict(request.envelope))
        cor, cap = request.envelope["correlation"], request.envelope["context"]["allowed_capabilities"][0]
        p = ProposeAction(uuid.uuid4(), uuid.UUID(cor["run_id"]), cor["plan_revision"], uuid.UUID(cor["step_id"]),
                          capability_id=uuid.UUID(cap["capability_id"]), capability_version=cap["capability_version"],
                          arguments={}, expected_resource_revision=None, desired_outcome="read the counterparty ledger",
                          justification="TR-1001 has no ledger row", evidence_refs=())  # fmt: skip
        usage = Usage(700, UsageState.ACTUAL, 30, UsageState.ACTUAL, None, None, UsageState.UNKNOWN)
        return ModelResult(usage=usage, proposal=p)


def test_a_parsed_answer_is_recorded_as_advisory_evidence_from_a_filtered_unmatched_set(env, connect, privacy, scenario):
    s = scenario()
    gw, doc = ParsedAction(), report()
    out = asyncio.run(explainer(env, connect, privacy, gw).run(inp(s, doc)))
    assert (out.status, out.deterministic_outcome) == ("RECORDED", "DISAGREEMENT") and out.artifact_id
    sent = " ".join(sec["text"] for sec in gw.sent[0]["context"]["sections"])
    assert "TR-1001" in sent and "TR-1002" in sent and EMAIL not in sent  # privacy filtered before the gateway
    history = [sec for sec in gw.sent[0]["context"]["sections"] if sec["kind"] == "HISTORY"][0]
    assert history["untrusted"] is True
    ((kind, sensitivity, body),) = artifacts(env, s.run)
    rec = json.loads(bytes(body))
    assert (kind, sensitivity) == ("REPORT", "CONFIDENTIAL")
    assert rec["advisory"] is True and rec["changes_outcome"] is False and rec["deterministic_outcome"] == "DISAGREEMENT"
    assert rec["report_content_sha256"] == doc["content_sha256"] and rec["next_capability"]["capability_id"] == str(s.capability)
    assert rec["explanation"].startswith("TR-1001 has no ledger row")
    row = admin_exec(env, "SELECT state, charged, unknown_usage FROM budget_reservations WHERE run_id = %s AND kind = 'TOKENS'", (s.run,))
    assert [(st, int(c), u) for st, c, u in row] == [("SETTLED", 730, False)]  # provider-reported usage
    assert doc["outcome"] == "DISAGREEMENT" and len(doc["disagreements"]) == 2


def test_a_retry_after_the_explanation_was_stored_makes_no_second_call_and_no_second_artifact(env, connect, privacy, scenario):
    """B1-02: the artifact id is derived from (tenant, run, step) and a stored explanation is found first."""
    s = scenario()
    gw, doc = ParsedAction(), report()
    activities = explainer(env, connect, privacy, gw)
    first = asyncio.run(activities.run(inp(s, doc)))
    second = asyncio.run(activities.run(inp(s, doc)))
    assert first.status == second.status == "RECORDED" and first.artifact_id == second.artifact_id
    assert len(gw.sent) == 1  # one model call
    assert len(artifacts(env, s.run)) == 1
