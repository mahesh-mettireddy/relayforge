"""PAUSE then RESUME of a deterministic shadow run through the real API, relay, Temporal and worker, using the
HTTP calls of the CI seed (`scripts/ci/provision_ci_identity.py`, `pause_then_resume`).

Root cause pinned here: a RESUME sent before the worker has applied the PAUSE is accepted by the API (202), because
the control revision it names is still current. The worker then applies it while the run is PAUSING (or after the
PAUSE changed the control revision) and REJECTS it (INVALID_FOR_STATUS or STALE_REVISION), so the run stays PAUSED
for good. The seed therefore waits for PAUSED before it sends the RESUME.
"""

from __future__ import annotations

import asyncio
import importlib.util
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from journeylib import CountingPlanner, admin_rows, idem, relay_once, start_run, worker
from test_deterministic_shadow_journey import http, journey  # noqa: F401  (fixtures of the first journey)

from relayforge.worker.activities.deterministic import DeterministicStepExecutor

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location("rf_ci_seed", ROOT / "scripts" / "ci" / "provision_ci_identity.py")
assert _spec is not None and _spec.loader is not None
seed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(seed)


class _Operator:
    """The `Api.call` interface of the seed, over the journey's operator headers."""

    def __init__(self, client: httpx.Client, headers: dict[str, str]) -> None:
        self.http, self.headers = client, headers

    def call(self, method: str, path: str, body: object | None = None) -> tuple[int, dict[str, Any]]:
        headers = self.headers if method == "GET" else {**self.headers, **idem()}
        r = self.http.request(method, path, json=body, headers=headers)
        return r.status_code, (r.json() if r.content else {})


def _slow(env, secret_dir, file_root, privacy):  # type: ignore[no-untyped-def]
    from relayforge.infrastructure.credentials import FileSecretResolver
    from relayforge.worker.activities.shadow_adapters import FileRoots

    class Slow(DeterministicStepExecutor):
        """Holds the COMPUTE step so that the PAUSE is applied at the next boundary."""

        def __init__(self, *a: Any, **k: Any) -> None:
            super().__init__(*a, **k)
            self.entered, self.release = asyncio.Event(), asyncio.Event()

        async def execute(self, tenant_id, run_id, step_id, role):  # type: ignore[no-untyped-def]
            if role == "COMPUTE":
                self.entered.set()
                await self.release.wait()
            return await super().execute(tenant_id, run_id, step_id, role)

    return Slow(env.dsn["rf_worker"], FileSecretResolver(secret_dir), privacy, FileRoots({"example-exports": file_root}))


async def test_the_seed_pause_then_resume_completes_the_run(  # type: ignore[no-untyped-def]
    env, journey, http, client, secret_dir, file_root, privacy  # noqa: F811
) -> None:
    slow = _slow(env, secret_dir, file_root, privacy)
    queue = "rf-steer-" + str(time.monotonic_ns())
    operator = _Operator(http, journey.w.headers)
    async with worker(client, env, secret_dir, file_root, privacy, queue, CountingPlanner(), slow):
        run, handle = await start_run(http, client, env, journey.w, queue, journey.contract_rev)
        await asyncio.wait_for(slow.entered.wait(), 90)

        async def release_later() -> None:
            await asyncio.sleep(1.0)
            slow.release.set()

        releaser = asyncio.create_task(release_later())
        await asyncio.to_thread(seed.pause_then_resume, operator, str(run), timeout=90.0, poll=0.5)
        await releaser
        assert await asyncio.wait_for(handle.result(), 120) == "COMPLETED"
    states = [r[0] for r in admin_rows(env, "SELECT state FROM commands WHERE run_id = %s ORDER BY command_seq", (run,))]
    assert states == ["APPLIED", "APPLIED"]


async def test_a_resume_sent_before_the_pause_is_applied_is_rejected_and_the_run_stays_paused(  # type: ignore[no-untyped-def]
    env, journey, http, client, secret_dir, file_root, privacy  # noqa: F811
) -> None:
    slow = _slow(env, secret_dir, file_root, privacy)
    queue = "rf-stale-" + str(time.monotonic_ns())
    operator = _Operator(http, journey.w.headers)
    async with worker(client, env, secret_dir, file_root, privacy, queue, CountingPlanner(), slow):
        run, handle = await start_run(http, client, env, journey.w, queue, journey.contract_rev)
        await asyncio.wait_for(slow.entered.wait(), 90)
        status, _ = operator.call("POST", f"/v1/runs/{run}/commands", {"type": "PAUSE", "payload": {}})
        assert status == 202
        status, answer = operator.call(
            "POST", f"/v1/runs/{run}/commands", {"type": "RESUME", "expected_control_revision": 0, "payload": {}}
        )
        assert status == 409
        before_apply = answer["details"]["current_control_revision"]
        status, _ = operator.call(  # the seed's retry: accepted, because the PAUSE is not applied yet
            "POST", f"/v1/runs/{run}/commands",
            {"type": "RESUME", "expected_control_revision": before_apply, "payload": {}},
        )
        assert status == 202
        slow.release.set()
        for _ in range(60):
            rows = admin_rows(env, "SELECT state, reject_reason_code FROM commands WHERE run_id = %s AND command_seq = 2", (run,))
            if rows and rows[0][0] != "PERSISTED":
                break
            await asyncio.sleep(0.5)
        assert rows[0][0] == "REJECTED" and rows[0][1] in {"INVALID_FOR_STATUS", "STALE_REVISION"}, rows
        assert operator.call("GET", f"/v1/runs/{run}")[1]["status"] == "PAUSED"
        await relay_once(client, env, queue)
        status, _ = operator.call("POST", f"/v1/runs/{run}/cancel", {"reason": "cleanup"})
        assert status == 202
        assert await asyncio.wait_for(handle.result(), 90) == "CANCELLED"
