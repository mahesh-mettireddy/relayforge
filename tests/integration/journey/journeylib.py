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
from psycopg.types.json import Jsonb
from shadowutil import EXAMPLE_FORMAT
from temporalio import activity
from temporalio.client import Client
from temporalio.worker import Worker

from relayforge.infrastructure.credentials import FileSecretResolver
from relayforge.infrastructure.db.contract_store import ContractStore
from relayforge.infrastructure.db.mutations import Caller, StoreError
from relayforge.infrastructure.outbox.gateway import TemporalGateway
from relayforge.infrastructure.outbox.relay import OutboxRelay, RelayConfig
from relayforge.worker.activities.deterministic import (
    DeterministicActivities,
    DeterministicStepExecutor,
    deterministic_activity_functions,
)
from relayforge.worker.activities.run_lifecycle import RunActivities, run_activity_functions
from relayforge.worker.activities.shadow_adapters import FileRoots
from relayforge.worker.activities.validation import ValidationActivities, validation_activity_functions
from relayforge.worker.activities.validation_local import PlatformTargetFactory
from relayforge.worker.activities.validation_targets import SqlTargetFactory
from relayforge.worker.workflows.run import RunWorkflow
from relayforge.worker.workflows.validation import WORKFLOWS as VALIDATION_WORKFLOWS

PERMS = (
    "run:create", "run:read", "run:steer", "run:cancel", "run:revoke_capability", "run:adjust_budget",
    "connector:read", "connector:write", "connector:validate", "capability:read", "grant:read", "grant:write",
    "contract:read", "contract:write", "contract:publish", "policy:read", "policy:write", "artifact:read",
    "audit:read",
)  # fmt: skip
ROOT_NAME = "example-exports"
BUSINESS_DATE_FILES = {
    "baseline_file": "baseline_result.json",
    "left_file": "settlement_2026-12-01.csv",
    "right_snapshot_file": "ledger_2026-12-01.csv",
}
LEDGER_SQL = (
    "SELECT trade_ref, account_id, business_date, amount, currency, revision FROM settlement_ledger_v"
    " ORDER BY trade_ref, revision, amount"
)
DIGEST_FIELDS = ["trade_ref", "account_id", "business_date", "amount", "currency", "revision"]
BUDGETS = {
    "TOKENS": 1000, "WALL_TIME_MS": 600_000, "STEPS": 20, "MODEL_CALLS": 2, "TOOL_CALLS": 20,
    "RETRIES": 2, "OUTPUT_BYTES": 20_000_000,
}  # fmt: skip


class CountingPlanner:
    """The planner activity of the worker. The deterministic path must never call it."""

    def __init__(self) -> None:
        self.calls = 0

    @activity.defn(name="planner.plan_next")
    async def plan_next(self, inp: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        return {"outcome": "MODEL_UNAVAILABLE", "retryable": False}


def connector_bodies(example: SimpleNamespace) -> dict[str, dict[str, Any]]:
    return {
        "ledger": {
            "name": "legacy-ledger",
            "protocol": "SQL",
            "config": {
                "endpoint": {"host": example.host, "port": example.port, "dbname": example.dbname,
                             "user": example.reader, "sslmode": "prefer"},
                "queries": [{"name": "ledger_snapshot", "sql": LEDGER_SQL, "params": {}}],
                "capability": {"key": "ledger.read_snapshot", "adapter_id": "sql.example-ledger",
                               "destination": "sql:example-ledger", "data_classification": "INTERNAL",
                               "resource_resolver": "none"},
                "validation": {"query": "ledger_snapshot", "params": {},
                               "expected_fields": ["trade_ref", "amount", "currency"]},
                "timeout_ms": 3000,
            },
            "read_secret_ref": {"provider": "file", "ref": "example-reader-password"},
            "network_scopes": [f"{example.host}:{example.port}"],
        },
        "files": {
            "name": "settlement-exports",
            "protocol": "FILE",
            "config": {
                "root": ROOT_NAME, "allowed_suffixes": [".csv", ".psv", ".json"], "timeout_ms": 3000,
                "capability": {"key": "files.read", "adapter_id": "file.exports", "destination": "file:example-exports",
                               "data_classification": "INTERNAL", "resource_resolver": "path"},
                "validation": {"path": "settlement_2026-12-01.csv", "expected_fields": ["trade_ref", "amount", "currency"]},
            },
            "read_secret_ref": {"provider": "none"},
            "network_scopes": [],
        },
        "compute": {
            "name": "platform-compute",
            "protocol": "BUILTIN",
            "config": {
                "timeout_ms": 3000,
                "capability": {"key": "compute.match_records", "adapter_id": "compute", "destination": "compute:builtin",
                               "data_classification": "CONFIDENTIAL", "resource_resolver": "none"},
                "validation": {
                    "left": [{"trade_ref": "P-1", "amount": "10.10", "currency": "USD"},
                             {"trade_ref": "P-2", "amount": "5.00", "currency": "USD"}],
                    "right": [{"trade_ref": "P-1", "amount": "10.10", "currency": "USD"}],
                    "expected_fields": ["key", "category"],
                },
            },
            "read_secret_ref": {"provider": "none"},
            "network_scopes": [],
        },
    }  # fmt: skip


def step_graph() -> dict[str, Any]:
    return {
        "execution_mode": "deterministic",
        "deterministic": {
            "capabilities": {"file": "files.read", "query": "ledger.read_snapshot", "match": "compute.match_records"},
            "query": "ledger_snapshot",
            "baseline_format": {"category_map": dict(EXAMPLE_FORMAT.category_map)},
            "digest_fields": DIGEST_FIELDS,
            "key_field": "trade_ref", "amount_field": "amount", "currency_field": "currency",
            "tolerance": "0", "max_rows": 1000, "explain": False,
            # identifiers, amounts and dates of the synthetic ledger and settlement records, and the baseline output
            "exact_fields": ["entry_id", "trade_ref", "account_id", "business_date", "settle_date", "amount",
                             "currency", "revision", "rows", "baseline", "baseline_version", "counts", "exceptions", "inputs", "rules", "synthetic"],
        },
    }  # fmt: skip


def admin_rows(env: SimpleNamespace, query: str, params: Any = None) -> list[tuple[Any, ...]]:
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        cur = c.execute(query, params)
        return cur.fetchall() if cur.description else []


@asynccontextmanager
async def worker(
    client: Client, env: SimpleNamespace, secret_dir: Path, file_root: Path, privacy: Any, queue: str,
    planner: CountingPlanner, executor: DeterministicStepExecutor | None = None, explain: Any = None,
) -> AsyncIterator[Worker]:  # fmt: skip
    secrets = FileSecretResolver(secret_dir)
    roots = FileRoots({ROOT_NAME: file_root})
    dsn = env.dsn["rf_worker"]
    runner = executor or DeterministicStepExecutor(dsn, secrets, privacy, roots)
    validation = ValidationActivities(
        dsn, PlatformTargetFactory(SqlTargetFactory(secrets, privacy), secrets, privacy, roots)
    )
    w = Worker(
        client, task_queue=queue, workflows=[RunWorkflow, *VALIDATION_WORKFLOWS],
        activities=[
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
    """Register the three connectors through the API, give each its capability, validate through the real
    ValidationWorkflow. The capability rows are inserted as rf_admin: no service creates them yet (see
    docs/interface-requests/fin-runtime.md)."""
    out = SimpleNamespace(connector={}, revision={}, capability={}, report={})
    queue = "rf-journey-val-" + uuid.uuid4().hex[:8]
    for name, body in connector_bodies(example).items():
        r = http.post("/v1/connectors", json=body, headers={**w.headers, **idem()})  # noqa: ASYNC212
        assert r.status_code == 201, r.text
        out.connector[name] = uuid.UUID(r.json()["id"])
        out.revision[name] = admin_rows(env, "SELECT id FROM connector_revisions WHERE connector_id = %s",
                                        (out.connector[name],))[0][0]
        cap = uuid.uuid4()
        declared = body["config"]["capability"]
        with psycopg.connect(env.dsn["rf_admin"]) as c:
            c.execute(
                "INSERT INTO capabilities (tenant_id, id, connector_revision_id, capability_key, capability_version,"
                " descriptor, descriptor_hash, effect_class, risk_class, idempotency_support, reconcile_support,"
                " external_fencing, credential_class) VALUES (%s, %s, %s, %s, 1, %s, %s, 'READ', 'LOW', 'NONE',"
                " 'NONE', 'NONE', 'READ')",
                (w.tenant, cap, out.revision[name], declared["key"], Jsonb(declared), uuid.uuid4().bytes * 2),
            )
            c.commit()
        out.capability[name] = cap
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


def publish_contract(
    env: SimpleNamespace, w: SimpleNamespace, registered: SimpleNamespace, policy: uuid.UUID, graph: dict[str, Any],
    name: str = "settlement-reconciliation",
) -> uuid.UUID:  # fmt: skip
    """The contract goes through ContractStore (the service behind the API): the API schema `StepGraph` does not
    carry `execution_mode` yet (interface request in docs/interface-requests/fin-runtime.md)."""
    store = ContractStore(lambda: psycopg.connect(env.dsn["rf_api"]))
    caller = Caller(w.tenant, w.principal, "journey")
    s = w.seed
    draft = {
        "input_schema": {"type": "object", "required": list(BUSINESS_DATE_FILES), "additionalProperties": False,
                         "properties": {k: {"type": "string", "maxLength": 255} for k in BUSINESS_DATE_FILES}},
        "output_schema": {"type": "object"}, "business_assertions": {}, "budgets": BUDGETS, "default_mode": "shadow",
        "approval_policy": {}, "evaluation_requirements": {}, "step_graph": graph,
        "capability_ids": [str(c) for c in registered.capability.values()],
        "prompt_version_id": str(s.prompt), "model_profile_id": str(s.profile),
        "policy_version_id": str(policy), "privacy_version_id": str(s.privacy),
    }  # fmt: skip
    created = store.create_contract(caller, "journey-" + uuid.uuid4().hex, name, draft)
    contract_id = uuid.UUID(created.body["id"])
    draft_id = uuid.UUID(created.body["draft_revision_id"])
    revision = store.get_revision(caller, contract_id, draft_id)
    contract_row = admin_rows(env, "SELECT revision FROM contracts WHERE id = %s", (contract_id,))[0][0]
    try:
        published = store.publish(caller, contract_id, "journey-" + uuid.uuid4().hex, int(contract_row), draft_id,
                                  revision["content_hash"])
    except StoreError as exc:
        raise AssertionError(f"publication refused: {exc.field_errors}") from exc
    assert published.status == 201, published.body
    return draft_id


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
