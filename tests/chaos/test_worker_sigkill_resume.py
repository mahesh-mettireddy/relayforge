"""Chaos: a real run worker process is killed with SIGKILL and a new worker resumes the same run (T05, T14, NFR-08).

The reliability suite stops its worker gracefully. Here the process dies without any cleanup, so the running
planner attempt is only recovered through its Temporal start-to-close timeout, and the workflow task cache is lost.

Oracles: (1) the run ID, workflow ID, Temporal execution and pending state are unchanged by the kill, (2) the run
reaches the expected terminal state on the new worker, (3) the interrupted step is reused and charged once,
(4) a command committed while no worker lives is applied at the next boundary, and the planner is not called after
a cancel, (5) the Temporal history holds IDs and bounded codes only (no goal, no tenant marker, no token).
"""
import asyncio
import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest
from chaosutil import HERE, helper_pythonpath, sigkill
from fakes import ScriptedPlanner, finish
from harness import run_worker, signal_wakeup, start_run, until
from rundb import add_command, budget, command_row, event_types, make_run, run_row, step_states, workflow_id
from temporalio.client import Client

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]


@contextmanager
def killable_worker(db: SimpleNamespace, target: str, task_queue: str, workdir: Path, *, outcome: str = "",
                    release: bool = False) -> Iterator[SimpleNamespace]:
    entered, gate = workdir / "entered", workdir / "release"
    env = {**os.environ, "RF_CHAOS_TEMPORAL": target, "RF_CHAOS_DSN": db.dsn["rf_worker"],
           "RF_CHAOS_QUEUE": task_queue, "RF_CHAOS_ENTERED": str(entered), "PYTHONPATH": helper_pythonpath()}
    if release:
        env["RF_CHAOS_RELEASE"] = str(gate)
    if outcome:
        env["RF_CHAOS_OUTCOME"] = outcome
    proc = subprocess.Popen([sys.executable, str(HERE / "chaos_run_worker.py")], env=env,  # noqa: S603 - fixed argv
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        yield SimpleNamespace(proc=proc, entered=entered, release=gate)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


def _exists(path: Path) -> bool:
    return path.exists()


async def wait_file(path: Path, proc: subprocess.Popen[bytes], limit: float = 60.0) -> None:
    end = time.monotonic() + limit
    while not _exists(path):
        if proc.poll() is not None:
            raise AssertionError(f"worker exited early: {proc.stderr.read().decode()[-2000:] if proc.stderr else ''}")
        assert time.monotonic() < end, f"{path.name} not written in time"
        await asyncio.sleep(0.05)


def assert_history_is_bounded(history_json: str, tenant: SimpleNamespace, *secrets_: str) -> None:
    text = history_json.lower()
    assert "synthetic goal" not in text and tenant.marker.lower() not in text
    for s in secrets_:
        assert s.lower() not in text


async def test_sigkill_mid_planner_attempt_resumes_on_a_new_worker_with_one_step_and_one_charge(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str,
    temporal_target: str, tmp_path: Path,
) -> None:
    run = make_run(admin, tenant)
    with killable_worker(db, temporal_target, task_queue, tmp_path) as w:
        handle = await start_run(client, tenant, run, task_queue)
        await wait_file(w.entered, w.proc)
        before = run_row(admin, run)
        execution = (await handle.describe()).run_id
        sigkill(w.proc)
    killed_at = time.monotonic()
    # (1) nothing moved and nothing was lost: the state is in PostgreSQL and the execution is in Temporal
    assert before["status"] == "PLANNING" and step_states(admin, run) == [("PLAN", "ACTIVE")]
    assert run_row(admin, run) == before
    assert budget(admin, run, "STEPS")["reserved"] == 1
    planner = ScriptedPlanner([finish()])
    async with run_worker(client, db, task_queue, planner):
        # the dead attempt is retried only after its start-to-close timeout (120 s), never in parallel
        assert await asyncio.wait_for(handle.result(), 240) == "COMPLETED"
    recovery_seconds = time.monotonic() - killed_at
    desc = await handle.describe()
    assert desc.run_id == execution and handle.id == workflow_id(tenant, run)  # the same execution
    # (3) the step of the dead attempt is reused, reserved once and settled once
    assert planner.calls == 1 and step_states(admin, run) == [("PLAN", "DONE")]
    steps = budget(admin, run, "STEPS")
    assert (steps["consumed"], steps["reserved"]) == (1, 0)
    assert budget(admin, run, "MODEL_CALLS")["reserved"] == 0
    seqs = [r[0] for r in admin.execute("SELECT sequence FROM run_events WHERE run_id = %s ORDER BY sequence", (run,))]
    assert seqs == list(range(1, len(seqs) + 1))  # no gap and no duplicate event from the replayed task
    history = json.dumps((await handle.fetch_history()).to_json_dict())
    assert_history_is_bounded(history, tenant)
    print(f"\nchaos: SIGKILL mid planner attempt, recovered to COMPLETED in {recovery_seconds:.1f}s "
          "(bounded by the 120 s planner start-to-close timeout)")


async def test_cancel_committed_while_the_killed_worker_is_gone_applies_at_the_next_boundary(
    client: Client, db: SimpleNamespace, admin: "psycopg.Connection", tenant: SimpleNamespace, task_queue: str,
    temporal_target: str, tmp_path: Path,
) -> None:
    run = make_run(admin, tenant)
    with killable_worker(db, temporal_target, task_queue, tmp_path, outcome="MODEL_TIMEOUT", release=True) as w:
        handle = await start_run(client, tenant, run, task_queue)
        await wait_file(w.entered, w.proc)
        pause = add_command(admin, tenant, run, "PAUSE")
        await signal_wakeup(handle)
        w.release.write_text("go", encoding="utf-8")  # the attempt result is recorded, then PAUSE applies
        await until(lambda: run_row(admin, run)["status"] == "PAUSED")
        assert command_row(admin, pause) == ("APPLIED", None)
        sigkill(w.proc)
    paused = run_row(admin, run)
    cancel = add_command(admin, tenant, run, "CANCEL")
    await signal_wakeup(handle)  # delivered to Temporal while no worker exists
    await asyncio.sleep(1.0)
    assert run_row(admin, run) == paused and command_row(admin, cancel) == ("PERSISTED", None)
    planner = ScriptedPlanner([finish()])
    async with run_worker(client, db, task_queue, planner):
        assert await asyncio.wait_for(handle.result(), 120) == "CANCELLED"
    assert planner.calls == 0  # (4) nothing was planned after the cancel boundary
    assert command_row(admin, cancel) == ("APPLIED", None)
    final = run_row(admin, run)
    assert final["status"] == "CANCELLED" and final["terminal"] and final["applied_command_seq"] == 2
    assert event_types(admin, run).count("command.applied") == 2
    assert_history_is_bounded(json.dumps((await handle.fetch_history()).to_json_dict()), tenant)
