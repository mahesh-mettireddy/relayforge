"""T24 scenario 1: run admission latency, POST /v1/runs through the durable commit, excluding inference (NFR-01).

The API runs in its own process with production settings. Each sample is the client-side round trip of one
admission (202 after the commit of the run, its budgets, outbox row, event, audit and idempotency record), so it is
an upper bound of the server-side figure. Cold (the first admission after the server started) and warm are
reported separately. Concurrency is a series (SRD 2.1).

Asserted: every request is either admitted (202) or refused with a documented overload status (429 or 503 with
Retry-After, NFR-26), never a 5xx error; each warm level has at least 20 samples; and the NFR-01 target
p95 <= 200 ms at concurrency 1 (the only admission figure with a documented number). Higher concurrency levels are
reported against the same target as met or missed.
"""
import concurrent.futures
import time
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from api_helpers import admin, idem, make_world, run_body
from perfutil import db_sizes, summarize, versus

pytestmark = [pytest.mark.requires_db]

NFR01_P95_MS = 200.0  # SRD NFR-01 target
SERIES = ((1, 60), (10, 100), (25, 100))  # (concurrency, samples)
LOAD_QUOTA = 1000  # max_concurrent_runs of the measurement workspace, recorded in the report


def admit(client: httpx.Client, world: SimpleNamespace) -> tuple[float, int, str | None]:
    started = time.perf_counter()
    r = client.post("/v1/runs", json=run_body(world), headers={**world.headers, **idem()})
    elapsed = (time.perf_counter() - started) * 1000
    return elapsed, r.status_code, r.headers.get("retry-after")


def level(api: SimpleNamespace, world: SimpleNamespace, concurrency: int, samples: int) -> dict[str, Any]:
    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    with httpx.Client(base_url=api.base, timeout=30.0, limits=limits) as client:
        started = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(concurrency) as pool:
            results = list(pool.map(lambda _: admit(client, world), range(samples)))
        wall = time.perf_counter() - started
    accepted = [ms for ms, status, _ in results if status == 202]
    refused = [(status, ra) for _, status, ra in results if status in (429, 503)]
    other = sorted({status for _, status, _ in results if status not in (202, 429, 503)})
    out = summarize(accepted)
    out.update({"concurrency": concurrency, "requests": samples, "accepted": len(accepted),
                "refused_429_503": len(refused), "refused_without_retry_after": sum(1 for _, ra in refused if not ra),
                "unexpected_statuses": other, "throughput_per_s": round(len(accepted) / wall, 1), "warm": True,
                "error_rate": round((samples - len(accepted)) / samples, 4)})
    out["nfr01_p95_200ms"] = versus(out["p95_ms"], NFR01_P95_MS)
    return out


def set_quota(env, world, value: int) -> None:  # type: ignore[no-untyped-def]
    admin(env, "UPDATE workspace_settings SET max_concurrent_runs = %s, max_runs_per_hour = NULL WHERE tenant_id = %s",
          (value, world.tenant))


def test_run_admission_latency_cold_and_warm_series(api, env, keys, report, record_property) -> None:  # type: ignore[no-untyped-def]
    world = make_world(env, keys)
    set_quota(env, world, LOAD_QUOTA)
    report.configuration["admission_quota"] = {"max_concurrent_runs": LOAD_QUOTA, "max_runs_per_hour": None,
                                               "tenants": 1, "principals": 1}
    with httpx.Client(base_url=api.base, timeout=30.0) as client:
        cold_ms, cold_status, _ = admit(client, world)  # first admission after the server started
    assert cold_status == 202
    results: dict[str, Any] = {"cold": {"samples": 1, "first_request_ms": round(cold_ms, 2), "warm": False,
                                        "note": "single sample, no percentile"}}
    for concurrency, samples in SERIES:
        r = level(api, world, concurrency, samples)
        results[f"warm_c{concurrency}"] = r
        for key in ("p50_ms", "p95_ms", "max_ms", "throughput_per_s", "refused_429_503"):
            record_property(f"admission_c{concurrency}_{key}", r[key])
        assert r["unexpected_statuses"] == [], r  # NFR-26: overload is 429 or 503, never a 5xx error
        assert r["refused_without_retry_after"] == 0, r
        assert r["accepted"] >= 20, r  # enough samples for a percentile at every level
    results["database_rows_after"] = db_sizes(env.dsn["rf_admin"])
    results["method"] = ("client round trip of POST /v1/runs (shadow mode) on loopback, one tenant, one principal, "
                         "unique idempotency keys; excludes inference")
    report.add("run_admission", results)
    record_property("admission_cold_ms", round(cold_ms, 2))
    print(f"\nT24 admission: {results}")
    assert results["warm_c1"]["p95_ms"] <= NFR01_P95_MS, results["warm_c1"]  # NFR-01 target, concurrency 1


def test_a_reached_quota_is_refused_with_429_and_retry_advice_and_admits_nothing(api, env, keys, report) -> None:  # type: ignore[no-untyped-def]
    """NFR-26: at the admission limit the API refuses with 429 and Retry-After, and accepts no work it cannot queue."""
    world = make_world(env, keys)
    set_quota(env, world, 5)
    ((before,),) = admin(env, "SELECT count(*) FROM runs WHERE tenant_id = %s AND terminal_at IS NULL", (world.tenant,))
    free = 5 - int(before)  # the seeded workspace already holds active runs
    with httpx.Client(base_url=api.base, timeout=30.0) as client:
        results = [admit(client, world) for _ in range(12)]
    statuses = [s for _, s, _ in results]
    assert statuses[:free] == [202] * free and statuses[free:] == [429] * (12 - free), statuses
    assert all(ra and int(ra) > 0 for _, s, ra in results if s == 429)
    ((active,),) = admin(env, "SELECT count(*) FROM runs WHERE tenant_id = %s AND terminal_at IS NULL", (world.tenant,))
    assert active == 5
    refused_ms = [ms for ms, s, _ in results if s == 429]
    report.add("admission_backpressure", {"quota": 5, "requests": 12, "accepted": free, "refused_429": 12 - free,
                                          "refused_max_ms": round(max(refused_ms), 2), "warm": True})
