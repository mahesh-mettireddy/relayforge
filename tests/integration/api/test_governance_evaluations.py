"""API-060..064 and API-071/072 end to end (TASK-28, TASK-37): a dataset is registered over HTTP, a run is requested
over HTTP, the real outbox relay starts the real EvalRunWorkflow on a real Temporal server, the worker grades the
cases with the grader role and the customer's real baseline script, the report is read over HTTP, and the evidence
activates a contract revision for a different principal. Holdout cases never appear in any response."""
import asyncio
import hashlib
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import psycopg
import pytest
import pytest_asyncio
from api_helpers import admin, err, idem, schema_check
from evalharness import EVALS, EXAMPLE, EXAMPLE_FORMAT
from gov_world import governance_world
from temporalio.client import Client
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from relayforge.entrypoints.worker import build_eval_activities
from relayforge.infrastructure.outbox.gateway import TemporalGateway
from relayforge.infrastructure.outbox.relay import OutboxRelay, RelayConfig
from relayforge.worker.activities.eval_baseline import BASELINE_FORMAT_ENV, BASELINE_SCRIPT_ENV
from relayforge.worker.activities.eval_run import eval_activity_functions
from relayforge.worker.workflows.eval_run import EvalRunWorkflow

pytestmark = pytest.mark.requires_db
CASE_KEYS_OF_THE_CASE_DOCUMENT = ("case_id", "split", "adversarial", "expected", "expected_reason_codes")


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def temporal() -> AsyncIterator[Client]:
    environment = await WorkflowEnvironment.start_local()
    try:
        yield environment.client
    finally:
        await environment.shutdown()


def case_documents() -> list[dict]:
    return [json.loads(p.read_text()) for split in ("dev", "holdout") for p in sorted((EVALS / split).glob("*.json"))]


def store_artifact(env, gw, doc: dict) -> uuid.UUID:  # type: ignore[no-untyped-def]
    body = json.dumps(doc, sort_keys=True).encode()
    artifact = uuid.uuid4()
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        c.execute(
            "INSERT INTO artifacts (tenant_id, id, kind, content_type, byte_size, checksum_sha256, sensitivity,"
            " storage_ref, retention_class, state, created_by) VALUES (%s, %s, 'INPUT_FILE', 'application/json', %s,"
            " %s, 'INTERNAL', %s, 'ret:artifact', 'ACTIVE', %s)",
            (gw.tenant, artifact, len(body), hashlib.sha256(body).digest(), f"pg:{artifact}", gw.maker.id))
        c.execute("INSERT INTO artifact_blobs (tenant_id, artifact_id, content) VALUES (%s, %s, %s)",
                  (gw.tenant, artifact, body))
        c.commit()
    return artifact


def dataset_request(env, gw, name: str) -> dict:  # type: ignore[no-untyped-def]
    cases = []
    for doc in case_documents():
        definition = {k: v for k, v in doc.items() if k not in CASE_KEYS_OF_THE_CASE_DOCUMENT}
        cases.append({
            "case_key": doc["case_id"], "split": doc["split"], "adversarial": doc["adversarial"],
            "input_artifact_id": str(store_artifact(env, gw, definition)), "expected": doc.get("expected") or {"none": True},
            "assertions": doc["expected_reason_codes"],
        })
    return {"name": name, "designation": "SYNTHETIC", "cases": cases, "provenance": {"source": "evals/financial-reconciliation"},
            "data_handling": "synthetic only, no personal data"}


@pytest.fixture()
def gw(env, keys):  # type: ignore[no-untyped-def]
    return governance_world(env, keys, extra={
        "maker": ("eval:read", "eval:write", "eval:run", "policy:read", "policy:write", "privacy:read", "privacy:write"),
        "checker": ("eval:read", "activation:publish", "activation:revoke"),
    })


async def deliver_and_run(temporal: Client, env, run_id: str, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    """The real relay delivers every pending row, the real worker activities run the workflow it starts."""
    fmt = tmp_path / "baseline_format.json"
    fmt.write_text(json.dumps({"category_map": dict(EXAMPLE_FORMAT.category_map)}))
    activities = build_eval_activities(
        env.dsn["rf_worker"], env.dsn["rf_grader"],
        {BASELINE_SCRIPT_ENV: str(EXAMPLE / "baseline" / "baseline.py"), BASELINE_FORMAT_ENV: str(fmt)})
    queue = "eval-" + uuid.uuid4().hex[:8]
    async with Worker(temporal, task_queue=queue, workflows=[EvalRunWorkflow], activities=eval_activity_functions(activities)):
        with psycopg.connect(env.dsn["rf_relay"]) as relay_conn:
            stats = await OutboxRelay(TemporalGateway(temporal), RelayConfig("relay-test", queue, batch_size=1000)).run_once(relay_conn)
        assert stats.delivered >= 1 and stats.failed == 0
        for _ in range(240):  # the workflow runs on the worker: wait for the run to leave QUEUED/RUNNING
            state = admin(env, "SELECT state FROM eval_runs WHERE id = %s", (run_id,))[0][0]
            if state not in ("QUEUED", "RUNNING"):
                return
            await asyncio.sleep(0.25)
    raise AssertionError("the evaluation run did not finish")


@pytest.mark.asyncio(loop_scope="session")
async def test_dataset_to_workflow_to_report_to_activation_over_http(http, api, gw, env, temporal, tmp_path) -> None:  # type: ignore[no-untyped-def]
    maker, _checker = gw.maker.headers, gw.checker.headers
    # --- API-061: register the dataset
    request = dataset_request(env, gw, "reconciliation-eval")
    created = http.post("/v1/eval-datasets", json=request, headers={**maker, **idem()})
    assert created.status_code == 201, created.text
    dataset = created.json()
    schema_check("EvalDataset", dataset)
    assert dataset["version_no"] == 1 and dataset["case_count"] == len(request["cases"])
    assert dataset["holdout_count"] == sum(c["split"] == "HOLDOUT" for c in request["cases"]) > 0
    assert "_relayforge_counts" not in dataset["provenance"] and dataset["provenance"]["source"]
    listed = http.get("/v1/eval-datasets", headers=maker).json()
    schema_check("Page_EvalDataset", listed)
    assert dataset["id"] in [d["id"] for d in listed["items"]]  # the seed adds datasets of its own
    holdout_snapshot = next(d for d in case_documents() if d["split"] == "HOLDOUT")["snapshot"]["settlement_csv"]
    assert holdout_snapshot not in json.dumps(listed) and holdout_snapshot not in created.text
    err(http.post("/v1/eval-datasets", json=request, headers={**gw.checker.headers, **idem()}), 403, "FORBIDDEN")
    # --- API-062: the contract revision's connector is not validated yet
    # The owner declares the registered dataset's hash before any run of it (EVAL-12).
    api.declaration["dataset_hash"] = admin(env, "SELECT encode(content_hash, 'hex') FROM eval_datasets WHERE id = %s",
                                            (dataset["id"],))[0][0]
    # and dates the declaration after the registration: one dated before it is refused as backdated (B3-02)
    api.declaration["declared_at"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    body = {"dataset_id": dataset["id"], "contract_revision_id": str(gw.seed.contract_rev), "kind": "OFFLINE"}
    admin(env, "UPDATE connector_revisions SET lifecycle_state = 'REGISTERED' WHERE tenant_id = %s", (gw.tenant,))
    err(http.post("/v1/eval-runs", json=body, headers={**maker, **idem()}), 409, "CONNECTOR_NOT_VALIDATED")
    err(http.post("/v1/eval-runs", json={**body, "kind": "REGRESSION"}, headers={**maker, **idem()}), 422, "VALIDATION_FAILED")
    err(http.post("/v1/eval-runs", json={**body, "dataset_id": str(uuid.uuid4())}, headers={**maker, **idem()}), 404, "NOT_FOUND")
    admin(env, "UPDATE connector_revisions SET lifecycle_state = 'SHADOW_READY' WHERE tenant_id = %s", (gw.tenant,))
    key = idem()
    accepted = http.post("/v1/eval-runs", json=body, headers={**maker, **key})
    assert accepted.status_code == 202, accepted.text
    schema_check("EvalRunAccepted", accepted.json())
    run_id = accepted.json()["eval_run_id"]
    replay = http.post("/v1/eval-runs", json=body, headers={**maker, **key})
    assert replay.status_code == 202 and replay.json() == accepted.json() and replay.headers["Idempotent-Replayed"] == "true"
    assert admin(env, "SELECT count(*) FROM outbox WHERE tenant_id = %s AND kind = 'START_EVAL_RUN'", (gw.tenant,)) == [(1,)]
    queued = http.get(f"/v1/eval-runs/{run_id}", headers=maker)
    assert queued.status_code == 200 and queued.json()["state"] == "QUEUED" and queued.json()["summary"] is None
    # --- relay, workflow, worker, grader
    await deliver_and_run(temporal, env, run_id, tmp_path)
    # --- API-063 and API-064
    done = http.get(f"/v1/eval-runs/{run_id}", headers=maker)
    run = done.json()
    schema_check("EvalRun", run)
    assert run["state"] in ("COMPLETED", "INCONCLUSIVE") and run["write_count"] == 0 and done.headers["ETag"]
    shadow = sum(d["executor"] == "SHADOW" for d in case_documents())  # cases of other executors are listed as skipped
    assert run["summary"]["denominator"] == shadow and run["environment"]["app_version"] == "api-test"
    assert any(n.startswith("VERDICT:") for n in run["summary"]["known_limitations"])
    runs = http.get("/v1/eval-runs", headers=maker, params={"dataset_id": dataset["id"], "state": run["state"]}).json()
    schema_check("Page_EvalRunSummary", runs)
    assert [r["id"] for r in runs["items"]] == [run_id] and runs["items"][0]["denominator"] == run["summary"]["denominator"]
    assert holdout_snapshot not in done.text  # no holdout input or expected value in the report
    assert admin(env, "SELECT count(*) FROM eval_results WHERE eval_run_id = %s", (run_id,)) == [(run["summary"]["denominator"],)]
    err(http.get(f"/v1/eval-runs/{uuid.uuid4()}", headers=maker), 404, "NOT_FOUND")


def test_publish_and_revoke_an_activation_over_http(http, gw, env) -> None:  # type: ignore[no-untyped-def]
    run_id = gw.seed.holdout_run  # the passing HOLDOUT run the world's own activation was published from
    admin(env, "UPDATE activations SET status = 'REVOKED', revoked_at = now(), revoked_by = %s, revoke_reason = 'test setup'"
               " WHERE tenant_id = %s AND status = 'ACTIVE'", (gw.checker.id, gw.tenant))
    revision = str(gw.seed.contract_rev)
    capabilities = [str(r[0]) for r in admin(env, "SELECT capability_id FROM contract_revision_capabilities"
                                                  " WHERE contract_revision_id = %s ORDER BY capability_id", (gw.seed.contract_rev,))]
    soon = "2099-01-01T00:00:00+00:00"
    body = {"contract_revision_id": revision, "eval_run_id": str(run_id), "capability_ids": capabilities,
            "expires_at": soon, "scope": {"modes": ["live"]}}
    checker = gw.checker.headers
    err(http.post("/v1/activations", json=body, headers={**gw.maker.headers, **idem()}), 403, "FORBIDDEN")
    err(http.post("/v1/activations", json={**body, "scope": {"modes": ["live", "shadow"]}}, headers={**checker, **idem()}),
        422, "VALIDATION_FAILED")
    err(http.post("/v1/activations", json={**body, "capability_ids": [str(uuid.uuid4())]}, headers={**checker, **idem()}),
        422, "VALIDATION_FAILED")
    err(http.post("/v1/activations", json={**body, "contract_revision_id": str(uuid.uuid4())}, headers={**checker, **idem()}),
        404, "NOT_FOUND")
    key = idem()
    ok = http.post("/v1/activations", json=body, headers={**checker, **key})
    assert ok.status_code == 201, ok.text
    activation = ok.json()
    schema_check("Activation", activation)
    assert activation["status"] == activation["effective_status"] == "ACTIVE" and activation["revision"] == 1
    assert activation["approver_principal_id"] == str(gw.checker.id) and activation["capability_ids"] == sorted(capabilities)
    assert activation["scope"] == {"modes": ["live"]} and ok.headers["ETag"] == '"1"'
    assert http.post("/v1/activations", json=body, headers={**checker, **key}).headers["Idempotent-Replayed"] == "true"
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'activation.published'"
                      " AND data ->> 'activation_id' = %s", (gw.tenant, activation["id"])) == [(1,)]
    listed = http.get("/v1/activations", headers=checker, params={"status": "ACTIVE"}).json()
    schema_check("Page_Activation", listed)
    assert [a["id"] for a in listed["items"]] == [activation["id"]]
    assert http.get("/v1/activations", headers=checker, params={"contract_id": str(gw.seed.contract)}).json()["items"]
    # a material change makes the effective status STALE before any sweep ran
    admin(env, "UPDATE dependency_versions SET current_revision_no = current_revision_no + 1 WHERE tenant_id = %s"
               " AND dep_type = 'PROMPT'", (gw.tenant,))
    stale = http.get("/v1/activations", headers=checker).json()["items"][0]
    assert stale["status"] == "ACTIVE" and stale["effective_status"] == "STALE"
    admin(env, "UPDATE dependency_versions SET current_revision_no = current_revision_no - 1 WHERE tenant_id = %s"
               " AND dep_type = 'PROMPT'", (gw.tenant,))
    # revoke: If-Match, reason, permission, audit
    url = f"/v1/activations/{activation['id']}/revoke"
    err(http.post(url, json={"reason": "withdrawn"}, headers={**checker, **idem()}), 428, "PRECONDITION_REQUIRED")
    err(http.post(url, json={"reason": "withdrawn"}, headers={**checker, **idem(), "If-Match": '"9"'}), 412, "PRECONDITION_FAILED")
    err(http.post(url, json={"reason": "withdrawn"}, headers={**gw.maker.headers, **idem(), "If-Match": '"1"'}), 403, "FORBIDDEN")
    revoked = http.post(url, json={"reason": "withdrawn"}, headers={**checker, **idem(), "If-Match": '"1"'})
    assert revoked.status_code == 200, revoked.text
    schema_check("Activation", revoked.json())
    assert revoked.json()["status"] == "REVOKED" and revoked.json()["revoke_reason"] == "withdrawn"
    assert revoked.json()["revoked_by"] == str(gw.checker.id) and revoked.json()["revision"] == 2
    err(http.post(url, json={"reason": "again"}, headers={**checker, **idem(), "If-Match": '"2"'}), 409, "STATE_CONFLICT")
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'activation.revoked'"
                      " AND data ->> 'activation_id' = %s", (gw.tenant, activation["id"])) == [(1,)]


def test_policies_and_privacy_policies_version_with_an_explicit_base(http, gw, env) -> None:  # type: ignore[no-untyped-def]
    maker = gw.maker.headers
    capability = str(gw.seed.read_cap)
    rule = {"rule_id": "allow-read", "effect": "ALLOW", "capabilities": [capability], "destinations": ["sql:ledger"],
            "data_classes": ["INTERNAL"]}
    deny = {"rule_id": "deny-all-writes", "effect": "HARD_DENY", "effects": ["WRITE"]}
    err(http.post("/v1/policies", json={"name": "p", "rules": [rule]}, headers={**gw.checker.headers, **idem()}), 403, "FORBIDDEN")
    err(http.post("/v1/policies", json={"name": "p", "rules": [{"rule_id": "x", "effect": "ALLOW"}]}, headers={**maker, **idem()}),
        422, "VALIDATION_FAILED")
    err(http.post("/v1/policies", json={"name": "p", "rules": [{**rule, "capabilities": [str(uuid.uuid4())]}]},
                  headers={**maker, **idem()}), 422, "VALIDATION_FAILED")
    err(http.post("/v1/policies", json={"name": "p", "rules": [rule, rule]}, headers={**maker, **idem()}), 422, "VALIDATION_FAILED")
    err(http.post("/v1/policies", json={"name": "p", "rules": [rule], "base_version_no": 1}, headers={**maker, **idem()}),
        422, "VALIDATION_FAILED")
    first = http.post("/v1/policies", json={"name": "p", "rules": [rule]}, headers={**maker, **idem()})
    assert first.status_code == 201, first.text
    schema_check("Policy", first.json())
    assert first.json()["version_no"] == 1 and first.json()["diff_from_version_no"] is None
    err(http.post("/v1/policies", json={"name": "p", "rules": [rule, deny]}, headers={**maker, **idem()}), 409, "REVISION_CONFLICT")
    second = http.post("/v1/policies", json={"name": "p", "rules": [rule, deny], "base_version_no": 1},
                       headers={**maker, **idem()})
    assert second.status_code == 201 and second.json()["version_no"] == 2
    assert second.json()["diff_from_version_no"] == 1 and "added 1: deny-all-writes" in second.json()["diff_summary"]
    assert second.json()["fingerprint"] != first.json()["fingerprint"]
    err(http.post("/v1/policies", json={"name": "p", "rules": [deny], "base_version_no": 1}, headers={**maker, **idem()}),
        409, "REVISION_CONFLICT")  # version 1 is no longer the latest
    page = http.get("/v1/policies", headers=maker, params={"diff_from": 1}).json()
    schema_check("Page_Policy", page)
    mine = [p for p in page["items"] if p["name"] == "p"]  # the seed holds a policy of its own
    assert [p["version_no"] for p in mine] == [2, 1] and mine[0]["diff_from_version_no"] == 1
    assert admin(env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'policy.created'",
                 (gw.tenant,)) == [(2,)]
    assert admin(env, "SELECT state, current_revision_no FROM dependency_versions WHERE tenant_id = %s AND dep_id = %s",
                 (gw.tenant, uuid.UUID(second.json()["id"]))) == [("CURRENT", 2)]
    privacy = {"name": "pii", "classification_rules": [{"rule_id": "mask-email", "entity_type": "EMAIL_ADDRESS",
                                                       "data_class": "CONFIDENTIAL", "handling": "MASK"}],
               "recognizer_config": {"entities": ["EMAIL_ADDRESS"], "min_score": "0.5", "custom_recognizers": []},
               "destination_allowlist": [{"destination": "sql:ledger", "max_data_class": "INTERNAL"}]}
    err(http.post("/v1/privacy-policies", json=privacy, headers={**gw.checker.headers, **idem()}), 403, "FORBIDDEN")
    made = http.post("/v1/privacy-policies", json=privacy, headers={**maker, **idem()})
    assert made.status_code == 201, made.text
    schema_check("PrivacyPolicy", made.json())
    err(http.post("/v1/privacy-policies", json=privacy, headers={**maker, **idem()}), 409, "REVISION_CONFLICT")
    err(http.post("/v1/privacy-policies", json={**privacy, "recognizer_config": {**privacy["recognizer_config"],
                                                                                  "fail_open": True}},
                  headers={**maker, **idem()}), 422, "VALIDATION_FAILED")  # no field switches the filter off
    listed = http.get("/v1/privacy-policies", headers=maker).json()
    schema_check("Page_PrivacyPolicy", listed)
    assert [p["name"] for p in listed["items"]].count("pii") == 1
    assert httpx.get(str(http.base_url) + "/v1/policies").status_code == 401
