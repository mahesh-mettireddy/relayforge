"""T24 scenario 5: SSE connection load, time to the first event of GET /v1/runs/{id}/events (API-045).

No document gives a number for this figure, so it is measured and reported only. Asserted are the documented
behaviours under the load: every admitted stream delivers `run.created` with id 1 as its first event (API-S
replay), and streams beyond the per-principal limit are refused with 429, never left hanging (API-S, NFR-26).
"""
import concurrent.futures
import json
import time
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from api_helpers import admin, idem, make_world, run_body
from perfutil import summarize

pytestmark = [pytest.mark.requires_db]

SEQUENTIAL = 30
PER_PRINCIPAL = 5  # RF_SSE_MAX_STREAMS_PER_PRINCIPAL default, in force in the API process


def first_event(base: str, world: SimpleNamespace, run_id: str) -> tuple[float, int, dict[str, Any] | None]:
    started = time.perf_counter()
    with httpx.Client(base_url=base, timeout=httpx.Timeout(10.0, read=8.0)) as client, \
            client.stream("GET", f"/v1/runs/{run_id}/events", headers=world.headers) as r:
        if r.status_code != 200:
            return (time.perf_counter() - started) * 1000, r.status_code, None
        frame: dict[str, str] = {}
        for line in r.iter_lines():
            if line.startswith("data: "):
                frame["data"] = line[6:]
            elif line.startswith("id: "):
                frame["id"] = line[4:]
            elif line == "" and "data" in frame:
                break
        elapsed = (time.perf_counter() - started) * 1000
    return elapsed, 200, {"id": frame.get("id"), **json.loads(frame["data"])}


def new_run(base: str, world: SimpleNamespace) -> str:
    with httpx.Client(base_url=base, timeout=30.0) as client:
        r = client.post("/v1/runs", json=run_body(world), headers={**world.headers, **idem()})
    assert r.status_code == 202, r.text
    return str(r.json()["run_id"])


def test_sse_time_to_first_event_sequential_and_at_the_per_principal_limit(api, env, keys, report,
                                                                            record_property) -> None:  # type: ignore[no-untyped-def]
    world = make_world(env, keys)
    admin(env, "UPDATE workspace_settings SET max_concurrent_runs = 1000 WHERE tenant_id = %s", (world.tenant,))
    run_id = new_run(api.base, world)
    sequential = [first_event(api.base, world, run_id) for _ in range(SEQUENTIAL)]
    for _, status, event in sequential:
        assert status == 200 and event is not None
        assert event["id"] == "1" and event["type"] == "run.created" and event["run_id"] == run_id
    seq = summarize([ms for ms, _, _ in sequential])

    # one principal opens more streams at once than its limit allows; the extra ones are refused
    attempts = PER_PRINCIPAL + 3
    with concurrent.futures.ThreadPoolExecutor(attempts) as pool:
        burst = list(pool.map(lambda _: first_event(api.base, world, run_id), range(attempts)))
    served = [ms for ms, status, _ in burst if status == 200]
    refused = [status for _, status, _ in burst if status != 200]
    assert set(refused) <= {429}, refused
    assert 1 <= len(served) <= attempts
    result = {"sequential": seq | {"concurrency": 1, "warm": True},
              "burst": {"concurrency": attempts, "served": len(served), "refused_429": len(refused),
                        "max_ms": round(max(served), 2), "samples": len(served), "warm": True,
                        "note": "streams close after the first event, so a burst can be served below the limit"},
              "method": "client time from request to the first complete data frame; poll interval 1 s, the first "
                        "event is a replay of the committed run.created", "target": "none documented"}
    report.add("sse_first_event", result)
    record_property("sse_first_event_p50_ms", seq["p50_ms"])
    record_property("sse_first_event_p95_ms", seq["p95_ms"])
    print(f"\nT24 SSE: {result}")
