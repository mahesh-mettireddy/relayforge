"""The first complete journey (ADR-29): a published deterministic contract runs through RunWorkflow on a real
Temporal server and a real worker, against the real example database and real CSV files, and the persisted
results match an independent oracle.

Oracles: `evals/tools/oracle.py` (a two-pointer merge written from the business rules, importing nothing from
RelayForge), the CSV files and the example database read directly, and the persisted hashes. Nothing here
compares the output with itself. Synthetic data only.
"""

from __future__ import annotations

import asyncio
import csv
import importlib.util
import json
import os
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import psycopg
import pytest
import pytest_asyncio
from api_helpers import add_revision
from journeylib import (
    BUSINESS_DATE_FILES,
    CountingPlanner,
    admin_rows,
    create_policy,
    draft_contract,
    grant_reads,
    idem,
    new_world,
    publish_contract,
    publish_request,
    register_and_validate,
    relay_once,
    start_run,
    step_graph,
    stored_doc,
    worker,
)
from temporalio.worker import Replayer

from relayforge.application.provisioning import settlement_workflow as flow
from relayforge.worker.activities.deterministic import DeterministicStepExecutor
from relayforge.worker.workflows.run import RunWorkflow

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = ROOT / "tests" / "fixtures" / "histories" / "run_deterministic.json"
_spec = importlib.util.spec_from_file_location("rf_eval_oracle", ROOT / "evals" / "tools" / "oracle.py")
assert _spec is not None and _spec.loader is not None
oracle = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(oracle)

ORACLE_CATEGORY = {
    "AMOUNT_MISMATCH": "amount_mismatch", "CURRENCY_MISMATCH": "currency_mismatch",
    "MISSING_IN_LEDGER": "missing_in_right", "MISSING_IN_SETTLEMENT": "missing_in_left",
    "DUPLICATE_IN_SETTLEMENT": "duplicate_in_left", "DUPLICATE_IN_LEDGER": "duplicate_in_right",
    "DUPLICATE_IN_BOTH": "duplicate_in_both",
}  # fmt: skip


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def journey(env, keys, api, client, example_db, secret_dir, file_root, privacy) -> SimpleNamespace:  # type: ignore[no-untyped-def]
    """Register, validate, grant, publish: everything before the first run."""
    with httpx.Client(base_url=api.base, timeout=30.0) as http:
        w = new_world(env, keys)
        registered = await register_and_validate(http, client, env, w, example_db, secret_dir, file_root, privacy)
        grants = grant_reads(http, w, registered)
        policy = create_policy(http, w, registered.capability)
        contract_rev = publish_contract(http, w, registered, policy, step_graph())
    return SimpleNamespace(w=w, registered=registered, grants=grants, policy=policy, contract_rev=contract_rev)


@pytest.fixture()
def http(api) -> Iterator[httpx.Client]:  # type: ignore[no-untyped-def]
    with httpx.Client(base_url=api.base, timeout=30.0) as c:
        yield c


def _queue() -> str:
    return "rf-journey-" + uuid.uuid4().hex[:8]


def _data_rows(name: str) -> list[dict[str, str]]:
    return list(csv.DictReader((ROOT / "examples" / "financial-reconciliation" / "data" / name).read_text().splitlines()))


async def _run(  # type: ignore[no-untyped-def]
    http, client, env, journey, secret_dir, file_root, privacy, planner, *, inputs=None, executor=None, explain=None,
) -> tuple[uuid.UUID, str]:
    queue = _queue()
    async with worker(client, env, secret_dir, file_root, privacy, queue, planner, executor, explain):
        run_id, handle = await start_run(http, client, env, journey.w, queue, journey.contract_rev, inputs)
        status = await asyncio.wait_for(handle.result(), 120)
    return run_id, str(status)


def _states(env, run: uuid.UUID) -> list[tuple[str, str, str | None]]:  # type: ignore[no-untyped-def]
    return [(r[0], r[1], r[2]) for r in admin_rows(
        env, "SELECT kind, state, expected_versions->>'deterministic_role' FROM steps WHERE run_id = %s ORDER BY step_no",
        (run,))]


def _audit(env, run: uuid.UUID) -> list[str]:  # type: ignore[no-untyped-def]
    return [r[0] for r in admin_rows(
        env, "SELECT event_type FROM audit_events WHERE run_id = %s ORDER BY occurred_at, id", (run,))]


# ---------------------------------------------------------------------------------------------------------
async def test_connectors_are_validated_and_authorized_before_publication(env, journey) -> None:  # type: ignore[no-untyped-def]
    reg = journey.registered
    for name, revision in reg.revision.items():
        state = admin_rows(env, "SELECT lifecycle_state, validated_at FROM connector_revisions WHERE id = %s", (revision,))[0]
        assert state[0] == "SHADOW_READY" and state[1] is not None, (name, state)
        report = admin_rows(env, "SELECT outcome, not_tested FROM validation_reports WHERE subject_id = %s", (revision,))[0]
        assert report[0] == "PASSED", (name, report)
    published = admin_rows(env, "SELECT state, content_hash IS NOT NULL FROM contract_revisions WHERE id = %s",
                           (journey.contract_rev,))[0]
    assert published == ("PUBLISHED", True)
    assert len(journey.grants) == 6
    assert {r[0] for r in admin_rows(
        env, "SELECT permission FROM grants WHERE tenant_id = %s AND id = ANY(%s)", (journey.w.tenant, journey.grants))
    } == {"capability:read", "connector:read"}


async def test_run_executes_deterministically_and_matches_the_independent_oracle(  # type: ignore[no-untyped-def]
    env, journey, http, client, example_db, secret_dir, file_root, privacy
) -> None:
    planner = CountingPlanner()
    run, status = await _run(http, client, env, journey, secret_dir, file_root, privacy, planner)
    if status != "COMPLETED":
        raise AssertionError((admin_rows(env, "SELECT status_reason FROM runs WHERE id = %s", (run,)),
                              _states(env, run), _audit(env, run)))
    assert planner.calls == 0  # no AI planning call
    assert _states(env, run) == [("READ", "DONE", "INPUTS"), ("READ", "DONE", "COMPUTE"), ("VERIFY", "DONE", "COMPARE")]
    assert admin_rows(env, "SELECT status, status_reason, mode FROM runs WHERE id = %s", (run,)) == [
        ("COMPLETED", "COMPLETED", "shadow")]

    # the persisted inputs are what the sources hold (compared with the files and the database directly)
    ledger_doc = stored_doc(env, run, "input.ledger")
    with psycopg.connect(example_db.admin_dsn) as c:
        db_rows = c.execute("SELECT trade_ref, account_id, business_date, amount, currency, revision"
                            " FROM settlement_ledger_v ORDER BY trade_ref, revision, amount").fetchall()
    stored_rows = ledger_doc["data"]["rows"]
    assert len(stored_rows) == len(db_rows) == 197
    assert [(r["trade_ref"], Decimal(r["amount"]), r["currency"], r["revision"]) for r in stored_rows] == [
        (r[0], r[3], r[4].strip(), r[5]) for r in db_rows]
    left_doc = stored_doc(env, run, "input.left")
    assert left_doc["data"]["text"] == (file_root / BUSINESS_DATE_FILES["left_file"]).read_text()
    import hashlib

    assert left_doc["data"]["sha256"] == hashlib.sha256((file_root / BUSINESS_DATE_FILES["left_file"]).read_bytes()).hexdigest()
    assert left_doc["capability_key"] == "files.read" and left_doc["provenance"] and left_doc["data_sha256"]

    # the candidate result equals the independent oracle: categories, exact decimals, counts
    expected: dict[str, Any] = oracle.expected(_data_rows("settlement_2026-12-01.csv"), _data_rows("ledger_2026-12-01.csv"))
    candidate = stored_doc(env, run, "candidate")
    assert candidate["status"] == "COMPUTED" and candidate["capability_key"] == "compute.match_records"
    result = candidate["result"]
    entries = {e["key"]: e for e in result["entries"]}
    unmatched = {e["key"]: e for e in result["entries"] if e["category"] != "matched"}
    assert {u["key"]: ORACLE_CATEGORY[u["category"]] for u in expected["unmatched"]} == {
        k: v["category"] for k, v in unmatched.items()}
    assert expected["unmatched_count"] == len(unmatched) > 0
    assert expected["matched_count"] == result["counts"]["matched"] == len(entries) - len(unmatched)
    amount = {u["key"]: u for u in expected["unmatched"] if u["category"] == "AMOUNT_MISMATCH"}
    assert amount  # the example plants amount differences
    for key, want in amount.items():
        assert Decimal(entries[key]["difference"]) == Decimal(want["difference"])  # exact decimals
    assert sum(Decimal(e["difference"]) for e in unmatched.values() if e["category"] == "amount_mismatch") == Decimal(
        expected["total_difference"])
    assert sorted(expected["missing_records"]["in_ledger"]) == sorted(
        k for k, v in unmatched.items() if v["category"] == "missing_in_right")

    # the comparison against the real baseline output is persisted with its snapshot verification
    report_doc = stored_doc(env, run, "comparison.report")
    report = report_doc["report"]
    assert report["outcome"] in ("AGREEMENT", "DISAGREEMENT")
    assert report["snapshot"]["same_snapshot"] is True and report["reason_codes"] == []
    assert report["compared_keys"] == len(entries)
    assert report["candidate_counts"]["matched"] == expected["matched_count"]
    assert report["write_capabilities_registered"] == 0
    # the baseline ignores currency (examples README): a currency mismatch is a disagreement, not a verdict
    currency = [k for k, v in unmatched.items() if v["category"] == "currency_mismatch"]
    assert sorted(d["key"] for d in report["disagreements"] if d["candidate"] == "currency_mismatch") == sorted(currency)
    assert report["agreed_keys"] + len(report["disagreements"]) == report["compared_keys"]

    # artifacts: one row per logical output with a content hash, linked to the run, in the API list
    names = {r[0] for r in admin_rows(env, "SELECT original_name FROM artifacts WHERE source_run_id = %s", (run,))}
    assert names == {f"{n}.json" for n in (
        "input.baseline", "input.left", "input.snapshot", "input.ledger", "candidate", "comparison.report")}
    listed = http.get(f"/v1/runs/{run}/artifacts", headers=journey.w.headers)
    assert listed.status_code == 200, listed.text
    assert len(listed.json()["items"]) == 6

    # audit evidence and events, one each, and Temporal history without business payloads
    audit = _audit(env, run)
    for event in ("run.deterministic_plan_created", "shadow.inputs_read", "shadow.candidate_computed",
                  "shadow.compared", "run.completed"):
        assert audit.count(event) == 1, (event, audit)
    handle = client.get_workflow_handle(admin_rows(env, "SELECT workflow_id FROM runs WHERE id = %s", (run,))[0][0])
    recorded = await handle.fetch_history()
    history = json.dumps(recorded.to_json_dict(), indent=1, sort_keys=True)
    assert "SYN-T-0000" not in history and "trade_ref" not in history
    assert "password" not in history.lower() and "secret" not in history.lower()
    await Replayer(workflows=[RunWorkflow]).replay_workflow(recorded)  # the code replays what it recorded
    if os.environ.get("RF_UPDATE_HISTORIES") == "1":  # the committed copy is replayed by tests/reliability/run
        FIXTURE.write_text(history + "\n", encoding="utf-8")
    budgets = {r[0]: (r[1], r[2]) for r in admin_rows(
        env, "SELECT kind, consumed, reserved FROM run_budgets WHERE run_id = %s", (run,))}
    assert budgets["STEPS"] == (3, 0) and budgets["TOOL_CALLS"] == (5, 0) and budgets["MODEL_CALLS"] == (0, 0)
    sens = dict(admin_rows(env, "SELECT original_name, sensitivity FROM artifacts WHERE source_run_id = %s", (run,)))
    inputs = {v for k, v in sens.items() if k.startswith("input.")}
    assert len(inputs) >= 1 and "RESTRICTED" not in inputs  # the example manifests declare INTERNAL
    assert sens["candidate.json"] == sens["comparison.report.json"] == "CONFIDENTIAL"  # B1-06: never below inputs
    print("JOURNEY_RESULT", json.dumps({  # measured values, shown with pytest -s
        "outcome": report["outcome"], "compared_keys": report["compared_keys"], "agreed_keys": report["agreed_keys"],
        "disagreements": len(report["disagreements"]), "candidate_counts": report["candidate_counts"],
        "baseline_counts": report["baseline_counts"], "oracle_unmatched": expected["unmatched_count"],
        "oracle_matched": expected["matched_count"], "oracle_total_difference": expected["total_difference"],
        "ledger_rows": len(stored_rows), "artifacts": len(names), "audit_rows": len(audit)}, sort_keys=True))


async def test_a_changed_ledger_after_the_snapshot_gives_inconclusive(  # type: ignore[no-untyped-def]
    env, journey, http, client, example_db, secret_dir, file_root, privacy
) -> None:
    planner = CountingPlanner()
    with psycopg.connect(example_db.admin_dsn, autocommit=True) as c:
        c.execute("UPDATE ledger_entries SET amount = amount + 0.01, revision = revision + 1 WHERE trade_ref = 'SYN-T-000001'")
    try:
        run, status = await _run(http, client, env, journey, secret_dir, file_root, privacy, planner)
    finally:
        with psycopg.connect(example_db.admin_dsn, autocommit=True) as c:
            c.execute("UPDATE ledger_entries SET amount = amount - 0.01, revision = revision - 1"
                      " WHERE trade_ref = 'SYN-T-000001'")
    report = stored_doc(env, run, "comparison.report")["report"]
    assert report["outcome"] == "INCONCLUSIVE" and "IC-02" in report["reason_codes"]
    assert report["snapshot"]["same_snapshot"] is False and report["disagreements"] == []
    assert status == "FAILED"
    assert admin_rows(env, "SELECT status_reason FROM runs WHERE id = %s", (run,)) == [("SHADOW_INCONCLUSIVE",)]
    assert _states(env, run)[-1] == ("VERIFY", "FAILED", "COMPARE")
    assert planner.calls == 0


async def test_a_changed_settlement_file_gives_inconclusive(  # type: ignore[no-untyped-def]
    env, journey, http, client, secret_dir, file_root, privacy
) -> None:
    planner = CountingPlanner()
    path = file_root / BUSINESS_DATE_FILES["left_file"]
    original = path.read_text()
    path.write_text(original.replace("47689.41", "47689.42", 1))  # the baseline hashed the original file
    try:
        run, status = await _run(http, client, env, journey, secret_dir, file_root, privacy, planner)
    finally:
        path.write_text(original)
    report = stored_doc(env, run, "comparison.report")["report"]
    assert report["outcome"] == "INCONCLUSIVE" and "IC-01" in report["reason_codes"] and status == "FAILED"


async def test_a_worker_killed_mid_run_resumes_without_a_second_write_or_charge(  # type: ignore[no-untyped-def]
    env, journey, http, client, secret_dir, file_root, privacy
) -> None:
    from relayforge.infrastructure.credentials import FileSecretResolver
    from relayforge.worker.activities.shadow_adapters import FileRoots

    class Dying(DeterministicStepExecutor):
        """The first worker reaches COMPUTE with the inputs stored and then never answers (it is killed)."""

        def __init__(self, *a: Any, **k: Any) -> None:
            super().__init__(*a, **k)
            self.entered = asyncio.Event()

        async def execute(self, tenant_id, run_id, step_id, role):  # type: ignore[no-untyped-def]
            if role == "COMPUTE":
                self.entered.set()
                await asyncio.Event().wait()
            return await super().execute(tenant_id, run_id, step_id, role)

    planner = CountingPlanner()
    first = Dying(env.dsn["rf_worker"], FileSecretResolver(secret_dir), privacy, FileRoots({"example-exports": file_root}))
    queue = _queue()
    async with worker(client, env, secret_dir, file_root, privacy, queue, planner, first):
        run, handle = await start_run(http, client, env, journey.w, queue, journey.contract_rev)
        await asyncio.wait_for(first.entered.wait(), 90)
        assert _states(env, run)[:2] == [("READ", "DONE", "INPUTS"), ("READ", "ACTIVE", "COMPUTE")]
        stored_before = {r[0] for r in admin_rows(env, "SELECT id FROM artifacts WHERE source_run_id = %s", (run,))}
        assert len(stored_before) == 4
    # the worker is gone: PostgreSQL still holds the run and the four stored inputs
    assert admin_rows(env, "SELECT status FROM runs WHERE id = %s", (run,)) == [("PLANNING",)]
    async with worker(client, env, secret_dir, file_root, privacy, queue, planner):
        assert await asyncio.wait_for(handle.result(), 120) == "COMPLETED"
    assert _states(env, run) == [("READ", "DONE", "INPUTS"), ("READ", "DONE", "COMPUTE"), ("VERIFY", "DONE", "COMPARE")]
    after = {r[0] for r in admin_rows(env, "SELECT id FROM artifacts WHERE source_run_id = %s", (run,))}
    assert stored_before <= after and len(after) == 6  # the inputs were not stored again
    audit = _audit(env, run)
    assert audit.count("shadow.inputs_read") == 1 and audit.count("shadow.compared") == 1
    budgets = {r[0]: (r[1], r[2]) for r in admin_rows(
        env, "SELECT kind, consumed, reserved FROM run_budgets WHERE run_id = %s", (run,))}
    assert budgets["STEPS"] == (3, 0) and budgets["TOOL_CALLS"] == (5, 0)  # four INPUTS reads and one COMPUTE read, each charged once
    assert planner.calls == 0


# ---------------------------------------------------------------------------------------------------------
async def test_a_revoked_grant_stops_the_next_run_and_no_input_is_read(  # type: ignore[no-untyped-def]
    env, journey, http, client, secret_dir, file_root, privacy
) -> None:
    w = journey.w
    # every active capability:read grant of the requester: the workspace-wide one of the world and the three
    # per-capability grants of the journey
    active = admin_rows(env, "SELECT id, revision, resource_type, resource_id FROM grants WHERE tenant_id = %s"
                        " AND principal_id = %s AND permission = 'capability:read' AND status = 'ACTIVE'",
                        (w.tenant, w.principal))
    assert len(active) == 4
    for grant_id, revision, _, _ in active:
        r = http.post(f"/v1/grants/{grant_id}/revoke", json={"reason": "journey test"},
                      headers={**w.headers, **idem(), "If-Match": f'"{revision}"'})
        assert r.status_code == 200, r.text
    try:
        run, status = await _run(http, client, env, journey, secret_dir, file_root, privacy, CountingPlanner())
    finally:  # restore the authorization for the tests that follow
        with psycopg.connect(env.dsn["rf_admin"]) as c:  # the requester can no longer grant what it lost
            for _, _, resource_type, resource_id in active:
                c.execute(
                    "INSERT INTO grants (tenant_id, id, principal_id, permission, resource_type, resource_id, status,"
                    " granted_by) VALUES (%s, %s, %s, 'capability:read', %s, %s, 'ACTIVE', %s)",
                    (w.tenant, uuid.uuid4(), w.principal, resource_type, resource_id, w.seed.checker),
                )
            c.commit()
    assert status == "FAILED"
    assert admin_rows(env, "SELECT status_reason FROM runs WHERE id = %s", (run,)) == [("CAPABILITY_NOT_AUTHORIZED",)]
    assert admin_rows(env, "SELECT count(*) FROM artifacts WHERE source_run_id = %s", (run,)) == [(0,)]  # nothing read
    assert _states(env, run)[0] == ("READ", "FAILED", "INPUTS")


async def test_publication_refuses_an_invalid_deterministic_plan(env, journey, http) -> None:  # type: ignore[no-untyped-def]
    """The schema accepts the field (a decimal string), the plan parser refuses it (ADR-29): nothing is published."""
    bad = step_graph()
    bad["deterministic"]["tolerance"] = "-1"
    contract, content_hash = draft_contract(http, journey.w, journey.registered, journey.policy, bad, "refused-plan")
    refused = publish_request(http, journey.w, contract, content_hash)
    assert refused.status_code == 422, refused.text
    assert {e["code"] for e in refused.json()["field_errors"]} == {"DETERMINISTIC_PLAN_INVALID"}
    assert admin_rows(env, "SELECT state FROM contract_revisions WHERE id = %s", (contract["draft_revision_id"],)) == [("DRAFT",)]
    # the API schema refuses a plan that lacks a capability role before it is stored
    missing = step_graph()
    del missing["deterministic"]["capabilities"]["match"]
    again = http.post("/v1/contracts", json={"name": "no-match", "draft": {
        **flow.contract_draft(list(journey.registered.capability.values()), prompt=journey.w.seed.prompt,
                              profile=journey.w.seed.profile, policy=journey.policy, privacy=journey.w.seed.privacy),
        "step_graph": missing}}, headers={**journey.w.headers, **idem()})
    assert again.status_code == 422, again.text


async def test_publication_refuses_unapproved_exact_fields_and_mixed_mode(env, journey, http) -> None:  # type: ignore[no-untyped-def]
    """B2-01, B2-04, B1-01: a container name, an exact field without a privacy rule and a mixed contract."""
    w, reg, policy = journey.w, journey.registered, journey.policy

    def refused(graph: dict[str, Any], name: str) -> set[str]:
        contract, content_hash = draft_contract(http, w, reg, policy, graph, name)
        r = publish_request(http, w, contract, content_hash)
        assert r.status_code == 422, r.text
        return {e["code"] for e in r.json()["field_errors"]}

    container = step_graph()
    container["deterministic"]["exact_fields"] = [*container["deterministic"]["exact_fields"], "rows"]
    assert refused(container, "exact-rows") == {"DETERMINISTIC_PLAN_INVALID"}
    mixed = step_graph()
    mixed["steps"] = [{"step_key": "send", "title": "send", "depends_on": [], "capability_ids": []}]
    assert refused(mixed, "mixed-steps") == {"DETERMINISTIC_PLAN_INVALID"}
    # the privacy version of the seed has no rule for the declared names
    s = w.seed
    draft = flow.contract_draft(list(reg.capability.values()), prompt=s.prompt, profile=s.profile,
                                policy=policy, privacy=s.privacy)
    draft["step_graph"] = step_graph()
    created = http.post("/v1/contracts", json={"name": "unapproved-exact", "draft": draft},
                        headers={**w.headers, **idem()})
    assert created.status_code == 201, created.text
    contract = created.json()
    rev = http.get(f"/v1/contracts/{contract['id']}/revisions/{contract['draft_revision_id']}", headers=w.headers)
    r = publish_request(http, w, contract, rev.json()["content_hash"])
    assert r.status_code == 422, r.text
    assert {e["code"] for e in r.json()["field_errors"]} == {"EXACT_FIELDS_NOT_APPROVED"}


async def test_a_deterministic_contract_with_an_invalid_plan_fails_closed(  # type: ignore[no-untyped-def]
    env, journey, http, client, secret_dir, file_root, privacy
) -> None:
    """A revision published before the plan was validated at publication (an older release) still fails closed."""
    broken = step_graph()
    del broken["deterministic"]["capabilities"]["match"]
    rev = add_revision(env, journey.w, step_graph=broken, input_schema={}, default_mode="shadow",
                       budgets=flow.BUDGETS, policy_version_id=journey.policy)
    planner = CountingPlanner()
    run, status = await _run(http, client, env, SimpleNamespace(**{**vars(journey), "contract_rev": rev}),
                             secret_dir, file_root, privacy, planner)
    assert status == "FAILED" and planner.calls == 0  # not turned into a planner run
    assert admin_rows(env, "SELECT status_reason FROM runs WHERE id = %s", (run,)) == [("DETERMINISTIC_PLAN_INVALID",)]
    assert _states(env, run) == []  # no step was invented


async def test_a_contract_that_needs_ai_planning_keeps_the_planner_path(  # type: ignore[no-untyped-def]
    env, journey, http, client, secret_dir, file_root, privacy
) -> None:
    rev = publish_contract(http, journey.w, journey.registered, journey.policy, {}, name="planner-contract")
    planner = CountingPlanner()  # answers MODEL_UNAVAILABLE, as the gateway does without a provider key
    run, status = await _run(http, client, env, SimpleNamespace(**{**vars(journey), "contract_rev": rev}),
                             secret_dir, file_root, privacy, planner)
    assert status == "FAILED" and planner.calls == 1
    assert admin_rows(env, "SELECT status_reason FROM runs WHERE id = %s", (run,)) == [("MODEL_UNAVAILABLE",)]
    assert _states(env, run) == [("PLAN", "FAILED", None)]  # no invented plan and no deterministic steps


async def test_a_cancel_is_honoured_at_the_next_step_boundary(  # type: ignore[no-untyped-def]
    env, journey, http, client, secret_dir, file_root, privacy
) -> None:
    class Slow(DeterministicStepExecutor):
        """Holds the COMPUTE step until the test has requested the cancel."""

        def __init__(self, *a: Any, **k: Any) -> None:
            super().__init__(*a, **k)
            self.entered, self.release = asyncio.Event(), asyncio.Event()

        async def execute(self, tenant_id, run_id, step_id, role):  # type: ignore[no-untyped-def]
            if role == "COMPUTE":
                self.entered.set()
                await self.release.wait()
            return await super().execute(tenant_id, run_id, step_id, role)

    from relayforge.infrastructure.credentials import FileSecretResolver
    from relayforge.worker.activities.shadow_adapters import FileRoots

    slow = Slow(env.dsn["rf_worker"], FileSecretResolver(secret_dir), privacy, FileRoots({"example-exports": file_root}))
    queue = _queue()
    async with worker(client, env, secret_dir, file_root, privacy, queue, CountingPlanner(), slow):
        run, handle = await start_run(http, client, env, journey.w, queue, journey.contract_rev)
        await asyncio.wait_for(slow.entered.wait(), 90)
        r = http.post(f"/v1/runs/{run}/cancel", json={"reason": "journey"}, headers={**journey.w.headers, **idem()})
        assert r.status_code == 202, r.text
        stats = await relay_once(client, env, queue)  # the wake-up signal of the command
        assert stats.failed == 0
        slow.release.set()
        assert await asyncio.wait_for(handle.result(), 90) == "CANCELLED"
    states = _states(env, run)
    assert ("VERIFY", "DONE", "COMPARE") not in states and states[-1][1] == "PENDING"  # COMPARE never ran
    assert admin_rows(env, "SELECT count(*) FROM artifacts WHERE source_run_id = %s AND original_name = %s",
                      (run, "comparison.report.json")) == [(0,)]


class NoProvider:
    """The explanation port with no model provider: what the gateway answers without a key. A test double of the
    model boundary only. The step, the budget and the audit around it are the real ones."""

    calls = 0

    async def run(self, inp: Any) -> Any:
        from relayforge.worker.activities.shadow_explain import ExplainResult

        NoProvider.calls += 1
        return ExplainResult("MODEL_UNAVAILABLE", inp.report["outcome"])


async def test_the_optional_explanation_reports_model_unavailable_and_changes_nothing(  # type: ignore[no-untyped-def]
    env, journey, http, client, secret_dir, file_root, privacy
) -> None:
    graph = step_graph()
    graph["deterministic"]["explain"] = True
    rev = publish_contract(http, journey.w, journey.registered, journey.policy, graph, name="with-explanation")
    planner = CountingPlanner()
    run, status = await _run(http, client, env, SimpleNamespace(**{**vars(journey), "contract_rev": rev}),
                             secret_dir, file_root, privacy, planner, explain=NoProvider())
    assert status == "COMPLETED" and planner.calls == 0 and NoProvider.calls == 1
    assert _states(env, run) == [("READ", "DONE", "INPUTS"), ("READ", "DONE", "COMPUTE"),
                                 ("VERIFY", "DONE", "COMPARE"), ("PLAN", "SKIPPED", "EXPLAIN")]  # never DONE
    outcome = stored_doc(env, run, "comparison.report")["report"]["outcome"]
    assert outcome == "DISAGREEMENT"  # the deterministic result is the same as without the explanation
    row = admin_rows(env, "SELECT reason_code, data FROM audit_events WHERE run_id = %s AND event_type = 'shadow.explanation'",
                     (run,))
    assert len(row) == 1 and row[0][0] == "MODEL_UNAVAILABLE" and row[0][1]["changes_outcome"] is False
    assert "explanation" not in {r[0].removesuffix(".json") for r in admin_rows(
        env, "SELECT original_name FROM artifacts WHERE source_run_id = %s", (run,))}  # nothing was made up
    budgets = {r[0]: (r[1], r[2]) for r in admin_rows(
        env, "SELECT kind, consumed, reserved FROM run_budgets WHERE run_id = %s", (run,))}
    assert budgets["STEPS"] == (4, 0) and budgets["MODEL_CALLS"] == (0, 0)


class Exploding:
    """The explanation port raises, as a transport or database error would (B1-07)."""

    async def run(self, inp: Any) -> Any:
        raise ConnectionError("gateway down")


async def test_a_failing_explanation_skips_its_step_and_the_run_completes(  # type: ignore[no-untyped-def]
    env, journey, http, client, secret_dir, file_root, privacy
) -> None:
    graph = step_graph()
    graph["deterministic"]["explain"] = True
    rev = publish_contract(http, journey.w, journey.registered, journey.policy, graph, name="explain-fails")
    run, status = await _run(http, client, env, SimpleNamespace(**{**vars(journey), "contract_rev": rev}),
                             secret_dir, file_root, privacy, CountingPlanner(), explain=Exploding())
    assert status == "COMPLETED"
    assert _states(env, run)[-1] == ("PLAN", "SKIPPED", "EXPLAIN")
    row = admin_rows(env, "SELECT reason_code FROM audit_events WHERE run_id = %s AND event_type = 'shadow.explanation'",
                     (run,))
    assert row == [("EXPLANATION_UNAVAILABLE",)]


async def test_tool_calls_are_charged_per_read_and_the_budget_stops_the_fourth(  # type: ignore[no-untyped-def]
    env, journey, http, client, secret_dir, file_root, privacy
) -> None:
    """B1-04: INPUTS makes four reads, so a limit of 3 refuses the step before any input is stored."""
    rev = publish_contract(http, journey.w, journey.registered, journey.policy, step_graph(),
                           name="tool-limit", budgets={"TOOL_CALLS": 3})
    run, status = await _run(http, client, env, SimpleNamespace(**{**vars(journey), "contract_rev": rev}),
                             secret_dir, file_root, privacy, CountingPlanner())
    assert status == "FAILED"
    assert admin_rows(env, "SELECT status_reason FROM runs WHERE id = %s", (run,)) == [("BUDGET_EXHAUSTED",)]
    assert admin_rows(env, "SELECT count(*) FROM artifacts WHERE source_run_id = %s", (run,)) == [(0,)]


# --------------------------------------------------------------------------------------------- N-04 (Round B)
def _write_capability(env, journey) -> uuid.UUID:  # type: ignore[no-untyped-def]
    """A WRITE capability row on the ledger revision. No product path registers one (the write gate is closed),
    so the row is inserted as an older release or a hand edit would leave it: the guards must still refuse it."""
    w, reg = journey.w, journey.registered
    read_cap = reg.capability["ledger"]
    cap = uuid.uuid4()
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(w.tenant),))
        c.execute(
            "INSERT INTO capabilities (tenant_id, id, connector_revision_id, capability_key, capability_version,"
            " descriptor, descriptor_hash, effect_class, risk_class, idempotency_support, reconcile_support,"
            " external_fencing, credential_class, verification_capability_id)"
            " SELECT tenant_id, %s, connector_revision_id, 'ledger.write', 1, descriptor, descriptor_hash, 'WRITE',"
            " 'HIGH', 'KEY', 'LOOKUP_BY_IDEMPOTENCY_KEY', 'NONE', 'WRITE', id"
            " FROM capabilities WHERE tenant_id = %s AND id = %s",
            (cap, w.tenant, read_cap),
        )
        c.commit()
    return cap


async def test_b1_01_a_deterministic_contract_with_a_write_capability_is_refused_at_publication_and_run(  # type: ignore[no-untyped-def]
    env, journey, http, client, secret_dir, file_root, privacy
) -> None:
    """B1-01: a deterministic contract that lists any non-READ capability is refused when it is published, and a
    revision that holds one anyway (published before the check existed) fails at binding with no input read."""
    w, reg, policy = journey.w, journey.registered, journey.policy
    write_cap = _write_capability(env, journey)
    s = w.seed
    draft = flow.contract_draft([*reg.capability.values(), write_cap], prompt=s.prompt, profile=s.profile,
                                policy=policy, privacy=s.privacy)
    draft["step_graph"] = step_graph()
    created = http.post("/v1/contracts", json={"name": "deterministic-with-write", "draft": draft},
                        headers={**w.headers, **idem()})
    assert created.status_code == 201, created.text  # a draft is stored, publication must refuse it
    contract = created.json()
    rev = http.get(f"/v1/contracts/{contract['id']}/revisions/{contract['draft_revision_id']}", headers=w.headers)
    r = publish_request(http, w, contract, rev.json()["content_hash"])
    assert r.status_code == 422, r.text
    errors = r.json()["field_errors"]
    assert any(e["code"] == "DETERMINISTIC_PLAN_INVALID" and "not READ" in e["message"] for e in errors), errors
    assert admin_rows(env, "SELECT state FROM contract_revisions WHERE id = %s",
                      (contract["draft_revision_id"],)) == [("DRAFT",)]

    rev_no = 100 + int(uuid.uuid4().int % 100000)
    revision = add_revision(env, w, step_graph=step_graph(), input_schema={}, default_mode="shadow",
                            budgets=flow.BUDGETS, policy_version_id=policy, revision_no=rev_no)
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute("SELECT set_config('app.tenant_id', %s, true)", (str(w.tenant),))
        for cap in (*reg.capability.values(), write_cap):
            c.execute("INSERT INTO contract_revision_capabilities (tenant_id, contract_revision_id, capability_id)"
                      " VALUES (%s, %s, %s)", (w.tenant, revision, cap))
        c.commit()
    planner = CountingPlanner()
    run, status = await _run(http, client, env, SimpleNamespace(**{**vars(journey), "contract_rev": revision}),
                             secret_dir, file_root, privacy, planner)
    assert status == "FAILED" and planner.calls == 0
    reason = admin_rows(env, "SELECT status_reason FROM runs WHERE id = %s", (run,))[0][0]
    assert reason == "CAPABILITY_NOT_READ", (reason, _states(env, run))
    assert admin_rows(env, "SELECT count(*) FROM artifacts WHERE source_run_id = %s", (run,)) == [(0,)]


async def test_b1_03_a_cancel_sent_while_a_step_keeps_failing_ends_the_run(  # type: ignore[no-untyped-def]
    env, journey, http, client, secret_dir, file_root, privacy
) -> None:
    """B1-03: COMPUTE raises on every attempt (a retryable fault). A CANCEL sent during the retries is applied
    at the loop top after the bounded retry, the run ends CANCELLED and COMPARE never runs."""

    class Failing(DeterministicStepExecutor):
        def __init__(self, *a: Any, **k: Any) -> None:
            super().__init__(*a, **k)
            self.attempts = 0
            self.failed = asyncio.Event()

        async def execute(self, tenant_id, run_id, step_id, role):  # type: ignore[no-untyped-def]
            if role == "COMPUTE":
                self.attempts += 1
                self.failed.set()
                raise RuntimeError("transient fault injected by the test")
            return await super().execute(tenant_id, run_id, step_id, role)

    from relayforge.infrastructure.credentials import FileSecretResolver
    from relayforge.worker.activities.shadow_adapters import FileRoots

    failing = Failing(env.dsn["rf_worker"], FileSecretResolver(secret_dir), privacy,
                      FileRoots({"example-exports": file_root}))
    queue = _queue()
    async with worker(client, env, secret_dir, file_root, privacy, queue, CountingPlanner(), failing):
        run, handle = await start_run(http, client, env, journey.w, queue, journey.contract_rev)
        await asyncio.wait_for(failing.failed.wait(), 90)
        r = http.post(f"/v1/runs/{run}/cancel", json={"reason": "step keeps failing"},
                      headers={**journey.w.headers, **idem()})
        assert r.status_code == 202, r.text
        stats = await relay_once(client, env, queue)
        assert stats.failed == 0
        assert await asyncio.wait_for(handle.result(), 150) == "CANCELLED"
    assert 1 <= failing.attempts <= 5  # bounded by _STEP_RETRY, never an endless retry
    states = _states(env, run)
    assert ("VERIFY", "DONE", "COMPARE") not in states, states
    assert admin_rows(env, "SELECT status FROM runs WHERE id = %s", (run,)) == [("CANCELLED",)]
    assert admin_rows(env, "SELECT count(*) FROM artifacts WHERE source_run_id = %s AND original_name = %s",
                      (run, "comparison.report.json")) == [(0,)]


async def test_b1_06_a_restricted_input_makes_every_derived_artifact_restricted(  # type: ignore[no-untyped-def]
    env, journey, http, client, secret_dir, file_root, privacy, monkeypatch
) -> None:
    """B1-06: the file capability declares RESTRICTED data. The stored file input is RESTRICTED, and the candidate
    and the comparison report computed from it are RESTRICTED too, never the CONFIDENTIAL floor."""
    from relayforge.worker.activities import deterministic

    real = deterministic._classification

    def restricted_files(cap: Any) -> str:
        return "RESTRICTED" if cap.key == "files.read" else real(cap)

    monkeypatch.setattr(deterministic, "_classification", restricted_files)
    run, status = await _run(http, client, env, journey, secret_dir, file_root, privacy, CountingPlanner())
    assert status == "COMPLETED", admin_rows(env, "SELECT status_reason FROM runs WHERE id = %s", (run,))
    sens = dict(admin_rows(env, "SELECT original_name, sensitivity FROM artifacts WHERE source_run_id = %s", (run,)))
    assert sens["input.left.json"] == "RESTRICTED"
    assert sens["input.ledger.json"] != "RESTRICTED"  # the SQL input keeps its own declared class
    assert sens["candidate.json"] == "RESTRICTED"
    assert sens["comparison.report.json"] == "RESTRICTED"


CANARY = {"name": "Corwin Halvorsen-Quill", "email": "corwin.halvorsen@example.com", "phone": "+1 415 555 0182"}


async def test_b2_04_a_canary_in_an_undeclared_column_is_masked_by_the_real_filter(  # type: ignore[no-untyped-def]
    env, journey, http, client, secret_dir, file_root, privacy
) -> None:
    """B2-04 (d), T08 style: the settlement file gains a `memo` column that is not a declared exact field, holding
    synthetic PII canaries. With the real Presidio filter none of them reaches the stored input artifact, while
    the declared exact fields (approved by ALLOW rules of the privacy version) keep their values."""
    path = file_root / BUSINESS_DATE_FILES["left_file"]
    original = path.read_text()
    lines = original.splitlines()
    memo = f"Call {CANARY['name']} at {CANARY['phone']} or {CANARY['email']}"
    path.write_text("\n".join([lines[0] + ",memo", *(f"{line},{memo}" for line in lines[1:])]) + "\n")
    try:
        run, _status = await _run(http, client, env, journey, secret_dir, file_root, privacy, CountingPlanner())
    finally:
        path.write_text(original)
    stored = json.dumps(stored_doc(env, run, "input.left"))
    for value in CANARY.values():
        assert value not in stored, value
    assert "Halvorsen" not in stored and "555 0182" not in stored
    assert "SYN-T-000001" in stored and "47689.41" in stored  # declared exact fields are kept
