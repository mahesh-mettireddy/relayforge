"""Demo capacity check: N users (default 5, `--concurrency N`), each in their own workspace, admit a run at once.

The demo profile allows one active run per workspace (workspace_settings.max_concurrent_runs = 1). The system under
test is the real API process with real PostgreSQL row-level security. Asserted:

  1. Admission: N workspaces admit one shadow run each, concurrently, and every one is accepted (202).
  2. Isolation: each user lists only their own run, and reading another workspace's run answers 404.
  3. Backpressure: N + 1 simultaneous admissions into one workspace whose limit is 1 accept exactly one run. Every
     other request is refused with 429 QUOTA_EXCEEDED and a positive Retry-After. Nothing is queued without bound and
     no request fails with a 5xx, and no workspace holds more active runs than its limit.
  4. The API process held no more PostgreSQL connections than its pool maximum plus the connections it holds outside
     the pool, which are counted before any load (idle connections minus the pool minimum).

Figures (latency, refused count, connections) go to the T24 report as measured values. No model is called.
"""
import concurrent.futures
import os
import time
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from api_helpers import admin, idem, make_world, run_body

pytestmark = [pytest.mark.requires_db]

DEMO_LIMIT = 1


def set_limit(env: SimpleNamespace, world: SimpleNamespace) -> None:
    # make_world seeds one active run. Finish it so the workspace starts with no active run, as a new demo does.
    admin(env, "UPDATE runs SET status = 'CANCELLED', terminal_at = now() WHERE tenant_id = %s AND id = %s",
          (world.tenant, world.run))
    admin(env, "UPDATE workspace_settings SET max_concurrent_runs = %s, max_runs_per_hour = NULL WHERE tenant_id = %s",
          (DEMO_LIMIT, world.tenant))


def admit(base: str, world: SimpleNamespace) -> tuple[int, dict[str, Any], str | None, float]:
    started = time.perf_counter()
    with httpx.Client(base_url=base, timeout=30.0) as client:
        r = client.post("/v1/runs", json=run_body(world), headers={**world.headers, **idem()})
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    return r.status_code, body, r.headers.get("retry-after"), (time.perf_counter() - started) * 1000


def api_connections(env: SimpleNamespace) -> int:
    print(admin(env, "SELECT pid, state, application_name, backend_start FROM pg_stat_activity WHERE datname = %s AND usename = 'rf_api'", (env.name,)))
    ((n,),) = admin(env, "SELECT count(*) FROM pg_stat_activity WHERE datname = %s AND usename = 'rf_api'",
                    (env.name,))
    return int(n)


def test_n_workspaces_admit_at_once_with_isolation_and_one_workspace_gets_backpressure(
        api, env, keys, report, concurrency, record_property) -> None:  # type: ignore[no-untyped-def]
    worlds = [make_world(env, keys, label=f"demo{i}") for i in range(concurrency)]
    crowded = make_world(env, keys, label="crowded")
    for w in (*worlds, crowded):
        set_limit(env, w)

    pool_min = int(os.environ.get("RF_API_POOL_MIN") or 1)
    idle = api_connections(env)
    unpooled = idle - pool_min  # connections of the API process outside its pool, measured before any load
    # 1. Admission: one run per workspace, all at once.
    with concurrent.futures.ThreadPoolExecutor(concurrency) as pool:
        first = list(pool.map(lambda w: admit(api.base, w), worlds))
    assert [status for status, *_ in first] == [202] * concurrency, [(s, b) for s, b, *_ in first]
    run_ids = [body["run_id"] for _, body, _, _ in first]
    assert len(set(run_ids)) == concurrency

    # 2. Isolation: own run only, and a foreign run id is not found.
    with httpx.Client(base_url=api.base, timeout=30.0) as client:
        for i, w in enumerate(worlds):
            listed = client.get("/v1/runs", headers=w.headers)
            assert listed.status_code == 200
            assert {item["id"] for item in listed.json()["items"]} == {run_ids[i], str(w.run)}  # the admitted run and the finished seed run
            foreign = client.get(f"/v1/runs/{run_ids[(i + 1) % concurrency]}", headers=w.headers)
            assert foreign.status_code == 404, foreign.text

    # 3. Backpressure: concurrency + 1 simultaneous admissions into one workspace with a limit of 1.
    attempts = concurrency + 1
    with concurrent.futures.ThreadPoolExecutor(attempts) as pool:
        crowd = list(pool.map(lambda _: admit(api.base, crowded), range(attempts)))
    statuses = sorted(status for status, *_ in crowd)
    assert statuses == [202] + [429] * (attempts - 1), statuses
    for status, body, retry_after, _ in crowd:
        if status == 429:
            assert body.get("code") == "QUOTA_EXCEEDED", body
            assert retry_after and int(retry_after) > 0
    ((active,),) = admin(env, "SELECT count(*) FROM runs WHERE tenant_id = %s AND terminal_at IS NULL",
                         (crowded.tenant,))
    assert active == DEMO_LIMIT

    connections = api_connections(env)
    configured_max = int(os.environ.get("RF_API_POOL_MAX") or 10)  # the API child inherits it
    assert connections <= configured_max + unpooled, (connections, configured_max, unpooled)
    refused_ms = [ms for status, _, _, ms in crowd if status == 429]
    admitted_ms = [ms for status, _, _, ms in first if status == 202]
    record_property("demo_admit_users", concurrency)
    record_property("demo_api_connections", connections)
    report.add("demo_admission", {
        "users_each_in_own_workspace": concurrency, "limit_per_workspace": DEMO_LIMIT, "admitted_concurrently": concurrency,
        "isolation_checked": True, "crowded_workspace_attempts": attempts, "crowded_accepted": 1,
        "crowded_refused_429": attempts - 1, "api_connections_idle": idle, "api_connections_after": connections, "pool_min": pool_min,
        "pool_max": configured_max, "api_connections_outside_pool": unpooled,
        "admit_max_ms": round(max(admitted_ms), 2), "refused_max_ms": round(max(refused_ms), 2), "warm": False,
        "note": "single burst, latencies are client round trips on loopback and not percentiles",
    })
