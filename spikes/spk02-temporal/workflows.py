"""SPK-02 workflow and activities. Isolated spike code, not imported by production code.

Payloads hold opaque IDs and small bounded strings only (INV: Temporal history carries no PII).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from temporalio import activity, workflow

TASK_QUEUE = "rf-spk02"


@dataclass
class RunInput:
    run_id: str
    action_id: str


@activity.defn
async def prepare_action(action_id: str) -> str:
    return f"prepared:{action_id}"


@activity.defn
async def dispatch_action(action_id: str) -> str:
    """Idempotent by receipt: the receipt file is the external side effect being counted."""
    receipts = Path(os.environ["SPK02_RECEIPT_DIR"])
    receipt = receipts / f"{action_id}.receipt"
    if receipt.exists():
        return f"already-dispatched:{action_id}"
    with receipt.open("a", encoding="utf-8") as fh:
        fh.write("dispatched\n")
    return f"dispatched:{action_id}"


@workflow.defn(name="ApprovalWorkflow")
class ApprovalWorkflow:
    def __init__(self) -> None:
        self._approved: bool | None = None
        self._state = "created"

    @workflow.signal
    def approval(self, approved: bool) -> None:
        self._approved = approved

    @workflow.query
    def state(self) -> str:
        return self._state

    @workflow.run
    async def run(self, inp: RunInput) -> str:
        opts = {"start_to_close_timeout": timedelta(seconds=30)}
        await workflow.execute_activity(prepare_action, inp.action_id, **opts)
        self._state = "awaiting_approval"
        await workflow.wait_condition(lambda: self._approved is not None)
        if not self._approved:
            self._state = "rejected"
            return "rejected"
        self._state = "dispatching"
        result = await workflow.execute_activity(dispatch_action, inp.action_id, **opts)
        self._state = "done"
        return result


@workflow.defn(name="SweepWorkflow")
class SweepWorkflow:
    """Stand-in for a scheduled reconciliation sweep."""

    @workflow.run
    async def run(self) -> str:
        return "swept"
