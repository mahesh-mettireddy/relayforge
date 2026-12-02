"""Test doubles for the two ports the run workflow depends on. They live in test code only.

`ScriptedPlanner` registers under the real activity name `planner.plan_next` and returns the same JSON shape as
`PlannerResult`. It never returns a plan: the only success outcome the run understands is PROPOSAL_FINISH.
`ScriptedReader` implements the READ step executor port.
"""
import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import psycopg
from temporalio import activity

from relayforge.worker.activities.run_lifecycle import ReadStepResult


class ScriptedPlanner:
    def __init__(self, script: list[dict[str, Any]], *, admin_dsn: str | None = None,
                 tenant: SimpleNamespace | None = None, hold: asyncio.Event | None = None) -> None:
        self.script, self.calls = list(script), 0
        self._admin_dsn, self._tenant, self.hold = admin_dsn, tenant, hold
        self.entered = asyncio.Event()

    @activity.defn(name="planner.plan_next")
    async def plan_next(self, inp: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        self.entered.set()
        if self.hold is not None:
            await self.hold.wait()
        out = dict(self.script[min(self.calls - 1, len(self.script) - 1)])
        usage = out.pop("usage", None)
        if usage is not None and self._admin_dsn and self._tenant:
            out["model_call_id"] = self._ledger(inp, usage)
        return out

    def _ledger(self, inp: dict[str, Any], usage: dict[str, Any]) -> str:
        """The real planner records one model_calls row per call. This writes the same row for the test."""
        call = uuid.uuid4()
        known = usage.get("input") is not None
        with psycopg.connect(self._admin_dsn or "") as c:
            c.execute(
                "INSERT INTO model_calls (tenant_id, id, run_id, step_id, model_profile_id, envelope_hash, "
                "dependency_vector_hash, outcome, failure_code, input_tokens, input_tokens_state, output_tokens, "
                "output_tokens_state, cost_state, reserved_tokens, started_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, 'FAILED', 'X', %s, %s, %s, %s, 'UNKNOWN', %s, now())",
                (self._tenant.tenant if self._tenant else None, call, inp["run_id"], inp["step_id"],
                 self._tenant.profile if self._tenant else None, b"e" * 32, b"d" * 32,
                 usage.get("input"), "ACTUAL" if known else "UNKNOWN", usage.get("output"),
                 "ACTUAL" if known else "UNKNOWN", usage.get("reserved", 100)),
            )
            c.commit()
        return str(call)


def finish() -> dict[str, Any]:
    return {"outcome": "PROPOSAL_FINISH"}


def failure(code: str, retryable: bool = False, **extra: Any) -> dict[str, Any]:
    return {"outcome": code, "retryable": retryable, **extra}


class ScriptedReader:
    def __init__(self, results: list[ReadStepResult] | None = None, hold: asyncio.Event | None = None) -> None:
        self.results = results or [ReadStepResult(True, None, 10)]
        self.calls: list[uuid.UUID] = []
        self.hold = hold
        self.entered = asyncio.Event()

    async def execute(self, tenant_id: uuid.UUID, run_id: uuid.UUID, step_id: uuid.UUID) -> ReadStepResult:
        self.calls.append(step_id)
        self.entered.set()
        if self.hold is not None:
            await self.hold.wait()
        return self.results[min(len(self.calls) - 1, len(self.results) - 1)]
