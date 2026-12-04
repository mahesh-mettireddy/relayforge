"""`ensure-demo-workspace` end to end (ADR-29): provisioning builds the business workflow through the application
commands and admits one real shadow run, which a real worker executes. Nothing is fabricated: the connectors are
validated by the real ValidationWorkflow against the real example database and files, the capabilities come from
`CapabilityService`, the contract is published by a resource-scoped publisher, and the operator reads the persisted
result through the authenticated API.
"""

from __future__ import annotations

import asyncio
import csv
import importlib.util
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import psycopg
import pytest
from identity_keys import ISSUER
from journeylib import CountingPlanner, admin_rows, connector_bodies, relay_once, worker

from relayforge.application.provisioning.model import Identity
from relayforge.application.provisioning.service import ProvisioningService
from relayforge.entrypoints import provisioning as cli
from relayforge.entrypoints.api import eval_settings_from_env
from relayforge.entrypoints.worker import build_eval_activities
from relayforge.infrastructure.provisioning import EvalConfig, PgDemoSteps, PgProvisioningRepository
from relayforge.worker.activities.eval_baseline import BASELINE_FORMAT_ENV, BASELINE_SCRIPT_ENV

pytestmark = pytest.mark.requires_db
ROOT = Path(__file__).resolve().parents[3]

_spec = importlib.util.spec_from_file_location("rf_eval_oracle_demo", ROOT / "evals" / "tools" / "oracle.py")
assert _spec is not None and _spec.loader is not None
oracle = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(oracle)


def _rows(name: str) -> list[dict[str, str]]:
    path = ROOT / "examples" / "financial-reconciliation" / "data" / name
    return list(csv.DictReader(path.read_text().splitlines()))


def _who(role: str) -> Identity:
    return Identity(ISSUER, f"demo-{role}-{uuid.uuid4().hex}", f"demo-{role}@example.test")


@pytest.mark.asyncio(loop_scope="session")
async def test_ensure_demo_workspace_registers_validates_publishes_and_runs(  # type: ignore[no-untyped-def]
    env, keys, api, client, example_db, secret_dir, file_root, privacy, tmp_path
) -> None:
    people = {role: _who(role) for role in ("operator", "reviewer", "engineer", "publisher", "activator")}
    evaluator = _who("evaluator")
    slug = f"demo-{uuid.uuid4().hex[:10]}"
    environ = {"RELAYFORGE_PROVISIONING_PROFILE": "demo", "RELAYFORGE_ENV": "demo"}

    def connect() -> psycopg.Connection[Any]:
        return psycopg.connect(env.dsn["rf_admin"])

    service = ProvisioningService(PgProvisioningRepository(connect), profile="demo", environ=environ,
                                  allowed_issuers=[ISSUER])
    evals = ROOT / "evals" / "financial-reconciliation"
    evaluation = EvalConfig(evals, eval_settings_from_env({
        "RELAYFORGE_EVAL_THRESHOLDS_FILE": str(evals / "thresholds.v1.json"), "RELAYFORGE_APP_VERSION": "journey"}))
    def connect_api() -> psycopg.Connection[Any]:  # the application stores run as rf_api (B2-07)
        return psycopg.connect(env.dsn["rf_api"])

    steps = PgDemoSteps(connect_api, connector_bodies=connector_bodies(example_db), evaluation=evaluation)
    baseline_format = tmp_path / "baseline-format.json"
    baseline_format.write_text((ROOT / "deploy" / "demo" / "baseline-format.json").read_text())
    eval_activities = build_eval_activities(env.dsn["rf_worker"], env.dsn["rf_grader"], {
        BASELINE_SCRIPT_ENV: str(ROOT / "examples" / "financial-reconciliation" / "baseline" / "baseline.py"),
        BASELINE_FORMAT_ENV: str(baseline_format)})
    queue = "rf-demo-" + uuid.uuid4().hex[:8]

    def call() -> dict[str, object]:
        return service.ensure_demo_workspace(
            workspace_slug=slug, operator=people["operator"], reviewer=people["reviewer"],
            engineer=people["engineer"], publisher=people["publisher"], evaluator=evaluator,
            activator=people["activator"], steps=steps, start_shadow_run=True, validation_wait_seconds=120,
        )

    def finished() -> bool:
        rows = admin_rows(env, "SELECT status FROM runs WHERE tenant_id = %s", (tenant,))
        return bool(rows) and rows[0][0] in ("COMPLETED", "FAILED")

    tenant = uuid.UUID(int=0)
    async with worker(client, env, secret_dir, file_root, privacy, queue, CountingPlanner(),
                       evaluation=eval_activities):
        task = asyncio.create_task(asyncio.to_thread(call))
        end = asyncio.get_running_loop().time() + 240
        while not task.done():
            await relay_once(client, env, queue)
            await asyncio.sleep(0.5)
            assert asyncio.get_running_loop().time() < end, "ensure-demo-workspace did not finish"
        out = await task
        tenant = uuid.UUID(str(out["workspace_id"]))
        while not finished():
            await relay_once(client, env, queue)
            await asyncio.sleep(0.5)
            assert asyncio.get_running_loop().time() < end, "the shadow run did not finish"

    report: dict[str, Any] = out["steps"]  # type: ignore[assignment]
    assert report["validation"]["status"] == "VALIDATED" and set(report["validation"]["states"].values()) == {
        "SHADOW_READY"}
    assert report["capabilities"]["status"] == "REGISTERED" and len(report["capabilities"]["capability_ids"]) == 3
    assert report["contract_publish"]["status"] == "PUBLISHED"
    assert report["reconciliation_records"]["status"] == "ADMITTED"
    # the evaluation record is real: the worker's engine graded the owner's frozen dataset with the declared thresholds
    evaluation_run = report["evaluation_run"]
    assert evaluation_run["state"] == "INCONCLUSIVE", evaluation_run
    stored = admin_rows(env, "SELECT state, kind, write_count, summary IS NOT NULL FROM eval_runs WHERE id = %s",
                        (uuid.UUID(evaluation_run["eval_run_id"]),))
    assert stored == [("INCONCLUSIVE", "OFFLINE", 0, True)]
    # Every measured metric passes. The verdict is INCONCLUSIVE only because seven security metrics have no
    # external measurement artifact yet (docs/governance/eval-thresholds-declaration.md). Nothing is invented,
    # so no activation exists and the report says why.
    assert evaluation_run["verdict"] == "INCONCLUSIVE"
    assert evaluation_run["reasons"] and all(r.startswith("METRIC_UNMEASURED:") for r in evaluation_run["reasons"])
    assert report["activation"]["status"] == "NOT_ACTIVATED" and "VERDICT_INCONCLUSIVE" in report["activation"]["reason"]
    assert admin_rows(env, "SELECT count(*) FROM activations WHERE tenant_id = %s", (tenant,)) == [(0,)]
    not_available = {k: v for k, v in report.items() if isinstance(v, dict) and v.get("status") == "NOT_AVAILABLE"}
    assert not_available == {}
    tenant = uuid.UUID(str(out["workspace_id"]))
    run_id = uuid.UUID(str(out["shadow_run_id"]))

    # separation of duties: each step was written by the principal that holds the permission
    actors = dict(admin_rows(
        env, "SELECT event_type, actor_principal_id FROM audit_events WHERE tenant_id = %s AND event_type IN"
        " ('connector.registered', 'contract.created', 'contract.published', 'run.admitted')", (tenant,)))
    assert str(actors["connector.registered"]) == out["engineer"]["principal_id"]  # type: ignore[index]
    assert str(actors["contract.created"]) == out["engineer"]["principal_id"]  # type: ignore[index]
    assert str(actors["contract.published"]) == out["publisher"]["principal_id"]  # type: ignore[index]
    assert str(actors["run.admitted"]) == out["operator"]["principal_id"]  # type: ignore[index]
    assert out["publisher"]["expires_at"] and out["activator"]["expires_at"]  # type: ignore[index]
    assert admin_rows(env, "SELECT count(*) FROM capabilities WHERE tenant_id = %s AND effect_class = 'WRITE'",
                      (tenant,)) == [(0,)]
    capability_audit = admin_rows(
        env, "SELECT count(*) FROM audit_events WHERE tenant_id = %s AND event_type = 'capability.registered'",
        (tenant,))
    assert capability_audit == [(3,)]

    # the run is the real, deterministic one: executed by the worker, no model call, independent oracle
    assert admin_rows(env, "SELECT status, mode FROM runs WHERE id = %s", (run_id,)) == [("COMPLETED", "shadow")]
    operator_token = keys.token(sub=people["operator"].subject)
    with httpx.Client(base_url=api.base, timeout=30.0) as http:
        headers = {"Authorization": f"Bearer {operator_token}"}
        listed = http.get(f"/v1/runs/{run_id}/artifacts", headers=headers)  # noqa: ASYNC212
        assert listed.status_code == 200, listed.text
        names = {a["original_name"] for a in listed.json()["items"]}
        assert names == {f"{n}.json" for n in
                         ("input.baseline", "input.left", "input.snapshot", "input.ledger", "candidate",
                          "comparison.report")}
        report_artifact = next(a for a in listed.json()["items"] if a["original_name"] == "comparison.report.json")
        body = http.get(  # noqa: ASYNC212
            f"/v1/artifacts/{report_artifact['id']}", params={"download": "true"}, headers=headers)
        assert body.status_code == 200, body.text
        comparison = body.json()["report"]
    expected: dict[str, Any] = oracle.expected(_rows("settlement_2026-12-01.csv"), _rows("ledger_2026-12-01.csv"))
    assert comparison["outcome"] in ("AGREEMENT", "DISAGREEMENT")
    assert comparison["candidate_counts"]["matched"] == expected["matched_count"]
    assert comparison["snapshot"]["same_snapshot"] is True

    # a second run of the command changes nothing: no second connector, contract or run
    rerun = SimpleNamespace(
        connectors=admin_rows(env, "SELECT count(*) FROM connector_instances WHERE tenant_id = %s", (tenant,)),
        contracts=admin_rows(env, "SELECT count(*) FROM contract_revisions WHERE tenant_id = %s", (tenant,)),
        runs=admin_rows(env, "SELECT count(*) FROM runs WHERE tenant_id = %s", (tenant,)),
        datasets=admin_rows(env, "SELECT count(*) FROM eval_datasets WHERE tenant_id = %s", (tenant,)),
        eval_runs=admin_rows(env, "SELECT count(*) FROM eval_runs WHERE tenant_id = %s", (tenant,)),
    )
    again = await asyncio.to_thread(call)
    assert again["shadow_run_id"] == out["shadow_run_id"]
    assert again["steps"]["contract_publish"]["status"] == "PUBLISHED"  # type: ignore[index]
    assert again["steps"]["evaluation_run"]["eval_run_id"] == evaluation_run["eval_run_id"]  # type: ignore[index]
    assert (rerun.connectors, rerun.contracts, rerun.runs, rerun.datasets, rerun.eval_runs) == (
        admin_rows(env, "SELECT count(*) FROM connector_instances WHERE tenant_id = %s", (tenant,)),
        admin_rows(env, "SELECT count(*) FROM contract_revisions WHERE tenant_id = %s", (tenant,)),
        admin_rows(env, "SELECT count(*) FROM runs WHERE tenant_id = %s", (tenant,)),
        admin_rows(env, "SELECT count(*) FROM eval_datasets WHERE tenant_id = %s", (tenant,)),
        admin_rows(env, "SELECT count(*) FROM eval_runs WHERE tenant_id = %s", (tenant,)),
    )


def test_the_command_line_accepts_every_role_and_the_shadow_run_flag() -> None:
    parser = cli.build_parser()
    argv = ["ensure-demo-workspace", "--profile", "demo", "--issuer", "http://x/dex", "--workspace", "demo-ws"]
    for role in ("operator", "reviewer", "engineer", "publisher", "evaluator", "activator"):
        argv += [f"--{role}-dex-user-id", str(uuid.uuid4()), f"--{role}-email", f"{role}@example.test"]
    args = parser.parse_args([*argv, "--start-shadow-run", "--validation-wait-seconds", "5"])
    assert args.start_shadow_run is True and args.validation_wait_seconds == 5.0
    assert args.engineer_dex_user_id and args.activator_dex_user_id and args.publisher_dex_user_id
