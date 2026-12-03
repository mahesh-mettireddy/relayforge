"""T24 scenarios 2 and 3: accepted workflows under bounded queue load and queue delay (SRD NFR-02, NFR-41).

N shadow runs are admitted through the API process, the real outbox relay delivers their START_RUN rows to a real
Temporal server, and the production RunWorkflow and run activities execute them on one worker. The planner is the
scripted double (no inference), so this measures RelayForge admission, delivery and orchestration only.

NFR-02 gives 100 accepted workflows as the target. Asserted: all N are admitted (202), each is started exactly once
in Temporal and reaches COMPLETED, and the report says "met" only because that happened. Queue delay (admission
commit to workflow start) and completion latency are measured and reported; no document gives a number for them.
"""
import asyncio
import concurrent.futures
import time
from datetime import UTC
from types import SimpleNamespace
from typing import Any

import httpx
import psycopg
import pytest
from api_helpers import add_revision, admin, idem, make_world, run_body
from fakes import ScriptedPlanner, finish
from harness import run_worker
from perfutil import db_sizes, summarize
from temporalio.client import Client

from relayforge.infrastructure.outbox.gateway import TemporalGateway
from relayforge.infrastructure.outbox.relay import OutboxRelay, RelayConfig

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]

N = 100  # SRD NFR-02 target count of accepted workflows
ADMIT_CONCURRENCY = 10


# budgets the load contract declares; COST is left out because the seeded contract has no currency
BUDGETS = {"TOKENS": 1000, "WALL_TIME_MS": 3_600_000, "STEPS": 1000, "MODEL_CALLS": 1000, "TOOL_CALLS": 1000,
           "RETRIES": 1000, "OUTPUT_BYTES": 1000}


def admit_all(base: str, world: SimpleNamespace, revision: str) -> list[tuple[int, str | None]]:
    with httpx.Client(base_url=base, timeout=30.0, limits=httpx.Limits(max_connections=ADMIT_CONCURRENCY)) as client:
        def one(_: int) -> tuple[int, str | None]:
            r = client.post("/v1/runs", json=run_body(world, contract_revision=revision), headers={**world.headers, **idem()})
            return r.status_code, (r.json()["run_id"] if r.status_code == 202 else None)

        with concurrent.futures.ThreadPoolExecutor(ADMIT_CONCURRENCY) as pool:
            return list(pool.map(one, range(N)))


def statuses(env: SimpleNamespace, tenant: object, ids: list[str]) -> dict[str, int]:
    rows = admin(env, "SELECT status, count(*) FROM runs WHERE tenant_id = %s AND id = ANY(%s::uuid[]) GROUP BY 1",
                 (tenant, ids))
    return {str(s): int(c) for s, c in rows}


async def test_one_hundred_accepted_shadow_workflows_complete_once_under_bounded_queue_load(
    api, env, keys, client: Client, report, record_property,  # type: ignore[no-untyped-def]
) -> None:
    world = make_world(env, keys)
    admin(env, "UPDATE workspace_settings SET max_concurrent_runs = %s WHERE tenant_id = %s", (N + 10, world.tenant))
    # the relay is cross-tenant by design: undelivered rows of the other scenarios' workspaces are removed so this
    # measurement covers exactly the N runs below
    admin(env, "DELETE FROM outbox WHERE tenant_id <> %s AND state <> 'DELIVERED'", (world.tenant,))
    revision = str(add_revision(env, world, budgets=BUDGETS, default_mode="shadow"))
    task_queue = f"rf-perf-{world.tenant.hex[:8]}"
    started = time.perf_counter()
    admitted = await asyncio.to_thread(admit_all, api.base, world, revision)
    admit_wall = time.perf_counter() - started
    ids = [rid for status, rid in admitted if status == 202 and rid]
    assert len(ids) == N, sorted({s for s, _ in admitted})

    cfg = RelayConfig(owner="perf-relay", task_queue=task_queue)  # production batch size and lease
    planner = ScriptedPlanner([finish()])
    relay_rounds = 0
    async with run_worker(client, env, task_queue, planner):
        t0 = time.perf_counter()
        with psycopg.connect(env.dsn["rf_relay"]) as conn:
            while True:
                stats = await OutboxRelay(TemporalGateway(client), cfg).run_once(conn)
                relay_rounds += 1
                if stats.claimed == 0:
                    done = statuses(env, world.tenant, ids)
                    if done.get("COMPLETED", 0) + done.get("FAILED", 0) == N:
                        break
                    await asyncio.sleep(0.2)
                assert time.perf_counter() - t0 < 600, statuses(env, world.tenant, ids)
        # the database row turns terminal inside the last activity; the workflow closes right after it
        wf_ids = [str(r[0]) for r in admin(env, "SELECT workflow_id FROM runs WHERE tenant_id = %s "
                                                "AND id = ANY(%s::uuid[])", (world.tenant, ids))]
        results = await asyncio.wait_for(
            asyncio.gather(*(client.get_workflow_handle(w).result() for w in wf_ids)), 120)
        orchestration_wall = time.perf_counter() - t0
    assert results == ["COMPLETED"] * N
    reasons = admin(env, "SELECT DISTINCT status_reason FROM runs WHERE tenant_id = %s AND id = ANY(%s::uuid[])", (world.tenant, ids))
    assert statuses(env, world.tenant, ids) == {"COMPLETED": N}, reasons

    rows = admin(env, "SELECT id, workflow_id, created_at, terminal_at FROM runs WHERE tenant_id = %s "
                      "AND id = ANY(%s::uuid[])", (world.tenant, ids))
    queue_delay, completion = [], []
    for _rid, wf, created, terminal in rows:
        desc = await client.get_workflow_handle(wf).describe()
        assert desc.status is not None and desc.status.name == "COMPLETED"
        queue_delay.append((desc.start_time.astimezone(UTC) - created).total_seconds() * 1000)
        completion.append((terminal - created).total_seconds() * 1000)
    wanted = {str(r[1]) for r in rows}
    executions = [w async for w in client.list_workflows(f"TaskQueue = '{task_queue}'") if w.id in wanted]
    assert len(executions) == N and len({w.id for w in executions}) == N  # each run started exactly once

    result: dict[str, Any] = {
        "accepted_workflows": N, "admit_concurrency": ADMIT_CONCURRENCY, "warm": True,
        "admission_wall_s": round(admit_wall, 2), "orchestration_wall_s": round(orchestration_wall, 2),
        "throughput_completed_per_s": round(N / orchestration_wall, 2), "relay_rounds": relay_rounds,
        "queue_delay_admission_to_start": summarize(queue_delay),
        "admission_to_completed": summarize(completion),
        "nfr02_100_accepted_workflows": "met",
        "method": "API admission in a separate process; relay batch 20 polled in a loop by the test; one worker "
                  "with default Temporal concurrency; scripted planner (no inference); queue delay includes the "
                  "relay polling done by the test, so it is an upper bound of a deployed relay",
        "database_rows_after": db_sizes(env.dsn["rf_admin"]),
    }
    report.add("accepted_workflows", result)
    for k in ("throughput_completed_per_s", "orchestration_wall_s"):
        record_property(f"workflows_{k}", result[k])
    record_property("workflows_queue_delay_p95_ms", result["queue_delay_admission_to_start"]["p95_ms"])
    print(f"\nT24 workflows: {result}")
