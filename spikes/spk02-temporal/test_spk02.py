"""SPK-02: Temporal Python SDK against a real local dev server (no mocks)."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
import pytest_asyncio
from temporalio import workflow
from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleIntervalSpec,
    SchedulePolicy,
    ScheduleOverlapPolicy,
    ScheduleSpec,
    WorkflowExecutionStatus,
)
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Replayer, Worker

from workflows import (
    TASK_QUEUE,
    ApprovalWorkflow,
    RunInput,
    SweepWorkflow,
    dispatch_action,
    prepare_action,
)

HERE = Path(__file__).parent


@pytest_asyncio.fixture(scope="module")
async def env() -> AsyncIterator[WorkflowEnvironment]:
    e = await WorkflowEnvironment.start_local()
    try:
        yield e
    finally:
        await e.shutdown()


@pytest.fixture
def receipts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SPK02_RECEIPT_DIR", str(tmp_path))
    return tmp_path


def _worker(client: Client) -> Worker:
    return Worker(
        client,
        task_queue=TASK_QUEUE,
        workflows=[ApprovalWorkflow, SweepWorkflow],
        activities=[prepare_action, dispatch_action],
    )


async def _wait_state(handle, want: str, timeout: float = 20.0) -> None:  # type: ignore[no-untyped-def]
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        try:
            if await handle.query(ApprovalWorkflow.state) == want:
                return
        except Exception:
            pass
        await asyncio.sleep(0.2)
    raise AssertionError(f"workflow never reached state {want}")


async def test_approval_signal_happy_path(env: WorkflowEnvironment, receipts: Path) -> None:
    wid = f"run:t1:{uuid.uuid4()}"
    async with _worker(env.client):
        h = await env.client.start_workflow(
            ApprovalWorkflow.run, RunInput("r1", "a1"), id=wid, task_queue=TASK_QUEUE
        )
        await _wait_state(h, "awaiting_approval")
        assert not (receipts / "a1.receipt").exists()  # nothing dispatched before approval
        await h.signal(ApprovalWorkflow.approval, True)
        assert await h.result() == "dispatched:a1"
    assert (receipts / "a1.receipt").read_text().count("dispatched") == 1


async def test_rejection_does_not_dispatch(env: WorkflowEnvironment, receipts: Path) -> None:
    async with _worker(env.client):
        h = await env.client.start_workflow(
            ApprovalWorkflow.run,
            RunInput("r2", "a2"),
            id=f"run:t1:{uuid.uuid4()}",
            task_queue=TASK_QUEUE,
        )
        await _wait_state(h, "awaiting_approval")
        await h.signal(ApprovalWorkflow.approval, False)
        assert await h.result() == "rejected"
    assert not (receipts / "a2.receipt").exists()


def _spawn_worker(target: str) -> subprocess.Popen[str]:
    p = subprocess.Popen(
        [sys.executable, str(HERE / "worker_main.py"), target],
        cwd=HERE,
        stdout=subprocess.PIPE,
        text=True,
        env=os.environ.copy(),
    )
    assert p.stdout is not None
    assert p.stdout.readline().strip() == "worker-ready"
    return p


async def test_worker_kill_and_resume_same_run(env: WorkflowEnvironment, receipts: Path) -> None:
    target = env.client.service_client.config.target_host
    wid = f"run:t1:{uuid.uuid4()}"
    w1 = _spawn_worker(target)
    try:
        h = await env.client.start_workflow(
            ApprovalWorkflow.run, RunInput("r3", "a3"), id=wid, task_queue=TASK_QUEUE
        )
        await _wait_state(h, "awaiting_approval")
        first_run_id = (await h.describe()).run_id
        w1.send_signal(signal.SIGKILL)
        w1.wait(timeout=10)
        assert w1.returncode == -signal.SIGKILL
        # Signal while no worker is alive: it is durably recorded in history.
        await h.signal(ApprovalWorkflow.approval, True)
        desc = await h.describe()
        assert desc.status == WorkflowExecutionStatus.RUNNING
        assert not (receipts / "a3.receipt").exists()
    finally:
        if w1.poll() is None:
            w1.kill()
    w2 = _spawn_worker(target)
    try:
        assert await asyncio.wait_for(h.result(), 30) == "dispatched:a3"
    finally:
        w2.kill()
        w2.wait(timeout=10)
    assert (await h.describe()).run_id == first_run_id
    assert (receipts / "a3.receipt").read_text().count("dispatched") == 1


@workflow.defn(name="ApprovalWorkflow")
class ChangedWorkflow:
    """Same name, but a different command sequence: a timer replaces the first activity."""

    @workflow.signal
    def approval(self, approved: bool) -> None:
        pass

    @workflow.run
    async def run(self, inp: RunInput) -> str:
        await asyncio.sleep(1)
        return "x"


async def test_replay_passes_and_nondeterminism_fails(
    env: WorkflowEnvironment, receipts: Path
) -> None:
    async with _worker(env.client):
        h = await env.client.start_workflow(
            ApprovalWorkflow.run,
            RunInput("r4", "a4"),
            id=f"run:t1:{uuid.uuid4()}",
            task_queue=TASK_QUEUE,
        )
        await _wait_state(h, "awaiting_approval")
        await h.signal(ApprovalWorkflow.approval, True)
        await h.result()
    history = await h.fetch_history()

    await Replayer(workflows=[ApprovalWorkflow]).replay_workflow(history)

    with pytest.raises(Exception) as exc:
        await Replayer(workflows=[ChangedWorkflow]).replay_workflow(history)
    assert "eterminism" in type(exc.value).__name__ or "eterminism" in str(exc.value), repr(exc.value)
    print("replay-failure-type", type(exc.value).__module__, type(exc.value).__name__)


async def test_start_policy_names_d_a18(env: WorkflowEnvironment, receipts: Path) -> None:
    wid = f"run:t1:{uuid.uuid4()}"
    kw = dict(
        id=wid,
        task_queue=TASK_QUEUE,
        id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
        id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING,
    )
    async with _worker(env.client):
        h1 = await env.client.start_workflow(ApprovalWorkflow.run, RunInput("r5", "a5"), **kw)  # type: ignore[arg-type]
        h2 = await env.client.start_workflow(ApprovalWorkflow.run, RunInput("r5", "a5"), **kw)  # type: ignore[arg-type]
        assert (await h1.describe()).run_id == (await h2.describe()).run_id
        await _wait_state(h1, "awaiting_approval")
        await h1.signal(ApprovalWorkflow.approval, True)
        await h1.result()
        # Closed workflow must never restart under the same ID.
        with pytest.raises(WorkflowAlreadyStartedError):
            await env.client.start_workflow(ApprovalWorkflow.run, RunInput("r5", "a5"), **kw)  # type: ignore[arg-type]
        # Post-close reconciliation uses the distinct ID recon:<tenant>:<action_id>:<n>.
        recon = await env.client.start_workflow(
            SweepWorkflow.run, id="recon:t1:a5:1", task_queue=TASK_QUEUE
        )
        assert await recon.result() == "swept"


async def test_schedule_skip_overlap_runs_sweep(env: WorkflowEnvironment) -> None:
    sid = f"sched-{uuid.uuid4()}"
    async with _worker(env.client):
        sh = await env.client.create_schedule(
            sid,
            Schedule(
                action=ScheduleActionStartWorkflow(
                    SweepWorkflow.run, id=f"sweep-{sid}", task_queue=TASK_QUEUE
                ),
                spec=ScheduleSpec(intervals=[ScheduleIntervalSpec(every=_td(3600))]),
                policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP),
            ),
        )
        try:
            await sh.trigger()
            for _ in range(50):
                d = await sh.describe()
                if d.info.num_actions >= 1:
                    break
                await asyncio.sleep(0.2)
            assert d.info.num_actions >= 1
        finally:
            await sh.delete()


def _td(seconds: int):  # type: ignore[no-untyped-def]
    from datetime import timedelta

    return timedelta(seconds=seconds)
