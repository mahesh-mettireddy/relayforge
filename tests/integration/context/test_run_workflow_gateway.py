"""End to end without a provider key (T04, T19, TASK-26): RunWorkflow on a real Temporal dev server, the real
run activities and planner activity on real PostgreSQL, and the real gateway process with no credential.

The run must end FAILED with MODEL_UNAVAILABLE. No proposal, no plan step beyond the PLAN round, nothing
completed, and the token reservation made before the call is settled at the reserved amount because the usage
is unknown. Synthetic data only.
"""

import uuid
from contextlib import asynccontextmanager

import psycopg
import pytest
import pytest_asyncio
from conftest import admin_exec
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from relayforge.infrastructure.context import PgContextStore, PiGatewayClient
from relayforge.worker.activities.deterministic import (
    DeterministicActivities,
    deterministic_activity_functions,
)
from relayforge.worker.activities.model_budget import PgModelBudget
from relayforge.worker.activities.planner import PlannerActivities, planner_activity_functions
from relayforge.worker.activities.run_lifecycle import RunActivities, run_activity_functions
from relayforge.worker.workflows.run import RunWorkflow, expected_workflow_id

pytestmark = pytest.mark.asyncio(loop_scope="module")


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def temporal():  # type: ignore[no-untyped-def]
    env = await WorkflowEnvironment.start_local()
    try:
        yield env
    finally:
        await env.shutdown()


async def test_a_run_without_a_provider_key_fails_with_model_unavailable(temporal, env, privacy, gateway, scenario):  # type: ignore[no-untyped-def]
    s = scenario(planned=False, all_budgets=True)
    worker_dsn = env.dsn["rf_worker"]

    @asynccontextmanager
    async def connect():  # type: ignore[no-untyped-def]
        async with await psycopg.AsyncConnection.connect(worker_dsn) as c:
            yield c

    planner = PlannerActivities(PgContextStore(connect), privacy, PiGatewayClient(gateway.url, gateway.secret),
                                budget=PgModelBudget(worker_dsn))  # fmt: skip
    queue = "rf-t04-" + uuid.uuid4().hex[:8]
    acts = [*run_activity_functions(RunActivities(worker_dsn)), *planner_activity_functions(planner),
            *deterministic_activity_functions(DeterministicActivities(worker_dsn))]
    async with Worker(temporal.client, task_queue=queue, workflows=[RunWorkflow], activities=acts):
        handle = await temporal.client.start_workflow(
            "RunWorkflow", {"tenant_id": str(s.tenant), "run_id": str(s.run)},
            id=expected_workflow_id(str(s.tenant), str(s.run)), task_queue=queue,
        )  # fmt: skip
        assert await handle.result() == "FAILED"

    status, reason = admin_exec(env, "SELECT status, status_reason FROM runs WHERE id = %s", (s.run,))[0]
    assert (status, reason) == ("FAILED", "MODEL_UNAVAILABLE")
    calls = admin_exec(env, "SELECT outcome, failure_code, input_tokens_state, output_tokens_state, reserved_tokens "
                            "FROM model_calls WHERE run_id = %s", (s.run,))  # fmt: skip
    assert len(calls) == 1  # MODEL_UNAVAILABLE is not retried
    outcome, code, in_state, out_state, reserved = calls[0]
    assert (outcome, code, in_state, out_state) == ("FAILED", "MODEL_UNAVAILABLE", "UNKNOWN", "UNKNOWN")
    steps = admin_exec(env, "SELECT id, kind, state FROM steps WHERE run_id = %s", (s.run,))
    assert [(k, st) for _, k, st in steps] == [("PLAN", "FAILED")]
    key = f"step:{steps[0][0]}"
    tokens = admin_exec(env, "SELECT reservation_key, amount, state, charged, unknown_usage FROM budget_reservations "
                             "WHERE run_id = %s AND kind = 'TOKENS'", (s.run,))  # fmt: skip
    assert [(k, int(a), st, int(c), u) for k, a, st, c, u in tokens] == [(key, reserved, "SETTLED", reserved, True)]
    budget = admin_exec(env, "SELECT reserved, consumed, unknown_usage_charged FROM run_budgets "
                             "WHERE run_id = %s AND kind = 'TOKENS'", (s.run,))[0]  # fmt: skip
    assert tuple(int(x) for x in budget) == (0, reserved, reserved)  # unknown usage is never free (DSP-13)
    assert admin_exec(env, "SELECT count(*) FROM action_proposals WHERE run_id = %s", (s.run,))[0][0] == 0
