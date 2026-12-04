"""Setup and readers of the deterministic shadow journey. Imported by name from the test modules."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import psycopg
from api_helpers import create_run, idem, make_world
from temporalio import activity
from temporalio.client import Client
from temporalio.worker import Worker

from relayforge.application.connectors.capabilities import CapabilityService
from relayforge.application.provisioning import settlement_workflow as flow
from relayforge.application.shadow.plan import exact_field_rules
from relayforge.infrastructure.credentials import FileSecretResolver
from relayforge.infrastructure.db.capability_store import PgCapabilityStore
from relayforge.infrastructure.outbox.gateway import TemporalGateway
from relayforge.infrastructure.outbox.relay import OutboxRelay, RelayConfig
from relayforge.worker.activities.deterministic import (
    DeterministicActivities,
    DeterministicStepExecutor,
    deterministic_activity_functions,
)
from relayforge.worker.activities.eval_run import eval_activity_functions
from relayforge.worker.activities.run_lifecycle import RunActivities, run_activity_functions
from relayforge.worker.activities.shadow_adapters import FileRoots
from relayforge.worker.activities.validation import ValidationActivities, validation_activity_functions
from relayforge.worker.activities.validation_local import PlatformTargetFactory
from relayforge.worker.activities.validation_targets import SqlTargetFactory
from relayforge.worker.workflows.eval_run import EvalRunWorkflow
from relayforge.worker.workflows.run import RunWorkflow
from relayforge.worker.workflows.validation import WORKFLOWS as VALIDATION_WORKFLOWS

PERMS = (
    "run:create", "run:read", "run:steer", "run:cancel", "run:revoke_capability", "run:adjust_budget",
    "connector:read", "connector:write", "connector:validate", "capability:read", "grant:read", "grant:write",
    "contract:read", "contract:write", "contract:publish", "policy:read", "policy:write", "privacy:read", "privacy:write", "artifact:read",
    "audit:read",
)  # fmt: skip
ROOT_NAME = flow.ROOT_NAME
BUSINESS_DATE_FILES = flow.BUSINESS_DATE_FILES


class CountingPlanner:
    """The planner activity of the worker. The deterministic path must never call it."""

    def __init__(self) -> None:
        self.calls = 0

    @activity.defn(name="planner.plan_next")
    async def plan_next(self, inp: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        return {"outcome": "MODEL_UNAVAILABLE", "retryable": False}


def connector_bodies(example: SimpleNamespace) -> dict[str, dict[str, Any]]:
    """The demo workflow's connector bodies, pointed at the journey's example database and secret."""
    endpoint = {"host": example.host, "port": example.port, "dbname": example.dbname, "user": example.reader,
                "sslmode": "prefer"}  # fmt: skip
    return flow.connector_bodies(endpoint=endpoint, secret_ref={"provider": "file", "ref": "example-reader-password"})


def step_graph() -> dict[str, Any]:
    return flow.step_graph()


def admin_rows(env: SimpleNamespace, query: str, params: Any = None) -> list[tuple[Any, ...]]:
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        cur = c.execute(query, params)
        return cur.fetchall() if cur.description else []


@asynccontextmanager
async def worker(
    client: Client, env: SimpleNamespace, secret_dir: Path, file_root: Path, privacy: Any, queue: str,
    planner: CountingPlanner, executor: DeterministicStepExecutor | None = None, explain: Any = None,
    evaluation: Any = None,
) -> AsyncIterator[Worker]:  # fmt: skip
    secrets = FileSecretResolver(secret_dir)
    roots = FileRoots({ROOT_NAME: file_root})
    dsn = env.dsn["rf_worker"]
    runner = executor or DeterministicStepExecutor(dsn, secrets, privacy, roots)
    validation = ValidationActivities(
        dsn, PlatformTargetFactory(SqlTargetFactory(secrets, privacy), secrets, privacy, roots)
    )
    w = Worker(
        client, task_queue=queue,
        workflows=[RunWorkflow, *VALIDATION_WORKFLOWS, *([EvalRunWorkflow] if evaluation else [])],
        activities=[
            *(eval_activity_functions(evaluation) if evaluation else []),
            *run_activity_functions(RunActivities(dsn, None, deterministic=runner)),
            *deterministic_activity_functions(DeterministicActivities(dsn, explain)),
            *validation_activity_functions(validation),
            planner.plan_next,
        ],
    )  # fmt: skip
    async with w:
        yield w


async def relay_once(client: Client, env: SimpleNamespace, queue: str) -> Any:
    with psycopg.connect(env.dsn["rf_relay"]) as conn:
        return await OutboxRelay(TemporalGateway(client), RelayConfig("journey", queue)).run_once(conn)


async def until(predicate: Any, limit: float = 60.0) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + limit
    while loop.time() < end:
        if predicate():
            return
        await asyncio.sleep(0.2)
    raise AssertionError("condition not reached in time")


async def register_and_validate(
    http: httpx.Client, client: Client, env: SimpleNamespace, w: SimpleNamespace, example: SimpleNamespace,
    secret_dir: Path, file_root: Path, privacy: Any,
) -> SimpleNamespace:  # fmt: skip
    """Register the three connectors through the API, bind one READ capability to each revision with
    `CapabilityService` (the service that provisioning uses: no API route writes capabilities and no SQL of this
    test does), then validate each through the real ValidationWorkflow, which checks the stored capability."""
    out = SimpleNamespace(connector={}, revision={}, capability={}, report={})
    queue = "rf-journey-val-" + uuid.uuid4().hex[:8]
    for name, body in connector_bodies(example).items():
        r = http.post("/v1/connectors", json=body, headers={**w.headers, **idem()})  # noqa: ASYNC212
        assert r.status_code == 201, r.text
        out.connector[name] = uuid.UUID(r.json()["id"])
        out.revision[name] = admin_rows(env, "SELECT id FROM connector_revisions WHERE connector_id = %s",
                                        (out.connector[name],))[0][0]
    service = CapabilityService(PgCapabilityStore(lambda: psycopg.connect(env.dsn["rf_admin"])))
    for name, rev in out.revision.items():
        out.capability[name] = service.register_read(w.tenant, rev, w.principal).capability_id
    async with worker(client, env, secret_dir, file_root, privacy, queue, CountingPlanner()):
        for name, cid in out.connector.items():
            r = http.post(  # noqa: ASYNC212
                f"/v1/connectors/{cid}/validate", json={"revision_id": str(out.revision[name])},
                headers={**w.headers, **idem()})
            assert r.status_code == 202, r.text
        stats = await relay_once(client, env, queue)
        assert stats.delivered >= 3 and stats.failed == 0, stats
        await until(lambda: all(
            admin_rows(env, "SELECT lifecycle_state FROM connector_revisions WHERE id = %s", (rev,))[0][0]
            in ("SHADOW_READY", "FAILED", "STALE") for rev in out.revision.values()), 120)
    for name, rev in out.revision.items():
        state = admin_rows(env, "SELECT lifecycle_state FROM connector_revisions WHERE id = %s", (rev,))[0][0]
        if state != "SHADOW_READY":
            report = admin_rows(env, "SELECT outcome, checks, not_tested FROM validation_reports"
                                " WHERE subject_id = %s", (rev,))[0]
            failed = [(c["name"], c["detail"]) for c in report[1] if not c["passed"]]
            raise AssertionError(f"{name} is {state}: {report[0]} failed={failed} not_tested={report[2]}")
    return out


def create_policy(http: httpx.Client, w: SimpleNamespace, caps: dict[str, uuid.UUID]) -> uuid.UUID:
    def allow(rule_id: str, cap: uuid.UUID, destination: str, data_class: str) -> dict[str, Any]:
        return {"rule_id": rule_id, "effect": "ALLOW", "capabilities": [str(cap)], "destinations": [destination],
                "data_classes": [data_class], "modes": ["shadow"], "effects": ["READ"]}

    rules = [
        allow("allow-ledger-read", caps["ledger"], "sql:example-ledger", "INTERNAL"),
        allow("allow-file-read", caps["files"], "file:example-exports", "INTERNAL"),
        allow("allow-compute", caps["compute"], "compute:builtin", "CONFIDENTIAL"),
    ]
    r = http.post("/v1/policies", json={"name": f"journey-{uuid.uuid4().hex[:6]}", "rules": rules},
                  headers={**w.headers, **idem()})
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


def create_privacy(http: httpx.Client, w: SimpleNamespace, graph: dict[str, Any]) -> uuid.UUID:
    """An approved privacy version that carries the exact-field rules of the graph (the publication gate)."""
    body = flow.privacy_body()
    exact = (graph.get("deterministic") or {}).get("exact_fields") or []
    body["name"] = f"journey-privacy-{uuid.uuid4().hex[:6]}"
    body["classification_rules"] = [body["classification_rules"][0], *exact_field_rules(exact, "INTERNAL")]
    r = http.post("/v1/privacy-policies", json=body, headers={**w.headers, **idem()})
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


def grant_reads(http: httpx.Client, w: SimpleNamespace, registered: SimpleNamespace) -> list[uuid.UUID]:
    ids = []
    for name, cap in registered.capability.items():
        for permission, resource_type, resource in (
            ("capability:read", "capability", cap), ("connector:read", "connector", registered.connector[name]),
        ):
            r = http.post("/v1/grants", json={"principal_id": str(w.principal), "permission": permission,
                                              "resource_type": resource_type, "resource_id": str(resource)},
                          headers={**w.headers, **idem()})
            assert r.status_code == 201, r.text
            ids.append(uuid.UUID(r.json()["id"]))
    return ids


def draft_contract(
    http: httpx.Client, w: SimpleNamespace, registered: SimpleNamespace, policy: uuid.UUID, graph: dict[str, Any],
    name: str = "settlement-reconciliation", budgets: dict[str, int] | None = None,
) -> tuple[dict[str, Any], str]:  # fmt: skip
    """POST /v1/contracts (API-021). Returns the contract and the content hash of its draft."""
    s = w.seed
    draft = flow.contract_draft(list(registered.capability.values()), prompt=s.prompt, profile=s.profile,
                                policy=policy, privacy=create_privacy(http, w, graph))
    draft["step_graph"] = graph
    if budgets:
        draft["budgets"] = {**draft["budgets"], **budgets}
    r = http.post("/v1/contracts", json={"name": name, "draft": draft}, headers={**w.headers, **idem()})
    assert r.status_code == 201, r.text
    contract = r.json()
    rev = http.get(f"/v1/contracts/{contract['id']}/revisions/{contract['draft_revision_id']}", headers=w.headers)
    assert rev.status_code == 200, rev.text
    return contract, rev.json()["content_hash"]


def publish_request(http: httpx.Client, w: SimpleNamespace, contract: dict[str, Any], content_hash: str) -> httpx.Response:
    """POST /v1/contracts/{id}/publish (API-026)."""
    return http.post(
        f"/v1/contracts/{contract['id']}/publish",
        json={"draft_revision_id": contract["draft_revision_id"], "expected_content_hash": content_hash},
        headers={**w.headers, **idem(), "If-Match": f'"{contract["revision"]}"'},
    )


def publish_contract(
    http: httpx.Client, w: SimpleNamespace, registered: SimpleNamespace, policy: uuid.UUID, graph: dict[str, Any],
    name: str = "settlement-reconciliation", budgets: dict[str, int] | None = None,
) -> uuid.UUID:  # fmt: skip
    """Draft and publish a contract over HTTP. The draft revision id is the published revision id."""
    contract, content_hash = draft_contract(http, w, registered, policy, graph, name, budgets)
    published = publish_request(http, w, contract, content_hash)
    assert published.status_code == 201, published.text
    return uuid.UUID(contract["draft_revision_id"])


async def start_run(
    http: httpx.Client, client: Client, env: SimpleNamespace, w: SimpleNamespace, queue: str, contract_rev: uuid.UUID,
    inputs: dict[str, str] | None = None,
) -> tuple[uuid.UUID, Any]:  # fmt: skip
    """Admission through the API, delivery by the real relay. Returns the run id and the workflow handle."""
    body = create_run(http, w, contract_revision=str(contract_rev), inputs=inputs or dict(BUSINESS_DATE_FILES),
                      goal="reconcile the settlement file against the legacy ledger")
    run_id = uuid.UUID(body["run_id"])
    stats = await relay_once(client, env, queue)
    assert stats.delivered >= 1 and stats.failed == 0, stats
    wf = admin_rows(env, "SELECT workflow_id FROM runs WHERE id = %s", (run_id,))[0][0]
    return run_id, client.get_workflow_handle(wf)


def new_world(env: SimpleNamespace, keys: Any) -> SimpleNamespace:
    return make_world(env, keys, perms=PERMS, label="journey")


def stored_doc(env: SimpleNamespace, run: uuid.UUID, name: str) -> dict[str, Any]:
    rows = admin_rows(
        env,
        "SELECT b.content, a.checksum_sha256 FROM artifacts a JOIN artifact_blobs b ON b.artifact_id = a.id"
        " WHERE a.source_run_id = %s AND a.original_name = %s",
        (run, f"{name}.json"),
    )
    assert len(rows) == 1, (name, len(rows))
    content = bytes(rows[0][0])
    import hashlib

    assert hashlib.sha256(content).digest() == bytes(rows[0][1])
    doc: dict[str, Any] = json.loads(content)
    return doc
