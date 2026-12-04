"""TASK-28, TASK-37: the relay's START_EVAL_RUN kind starts the real EvalRunWorkflow and the schedule's workflow
sweeps activations, on the production schema as the real roles, with a real Temporal server and the customer's
real baseline script. The grader credential reaches only the grading store of the eval activity."""
import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
import pytest_asyncio
from evaldb import (
    SPLIT_HOLDOUT,
    activation_stores,
    connector,
    ctx_of,
    declared_thresholds,
    in_future,
    prepare_world,
    register,
    run_eval,
)
from evalharness import EVALS, EXAMPLE, EXAMPLE_FORMAT
from temporalio.client import Client, WorkflowFailureError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from relayforge.entrypoints.worker import build_eval_activities
from relayforge.infrastructure.activation import PublishRequest
from relayforge.infrastructure.evaluation import PgEvalAdmin, load_declared_thresholds
from relayforge.infrastructure.outbox.relay import START_KINDS
from relayforge.worker.activities.activation_sweep import (
    ActivationSweepActivities,
    activation_sweep_functions,
)
from relayforge.worker.activities.eval_baseline import BASELINE_FORMAT_ENV, BASELINE_SCRIPT_ENV
from relayforge.worker.activities.eval_run import eval_activity_functions
from relayforge.worker.workflows.activation_sweep import (
    ActivationSweepInput,
    ActivationSweepResult,
    ActivationSweepWorkflow,
)
from relayforge.worker.workflows.eval_run import EvalRunResult, EvalRunWorkflow

pytestmark = [pytest.mark.requires_db, pytest.mark.asyncio(loop_scope="session")]


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def client() -> AsyncIterator[Client]:
    environment = await WorkflowEnvironment.start_local()
    try:
        yield environment.client
    finally:
        await environment.shutdown()


def baseline_env(tmp_path: Path) -> dict[str, str]:
    fmt = tmp_path / "baseline_format.json"
    fmt.write_text(json.dumps({"category_map": dict(EXAMPLE_FORMAT.category_map)}))
    return {BASELINE_SCRIPT_ENV: str(EXAMPLE / "baseline" / "baseline.py"), BASELINE_FORMAT_ENV: str(fmt)}


def admin_rows(env, sql, params=()):  # type: ignore[no-untyped-def]
    with psycopg.connect(env.dsn["rf_admin"]) as c:
        return c.execute(sql, params).fetchall()


async def test_the_relay_start_kind_runs_an_evaluation_through_the_workflow_to_stored_results(
    env, fresh, client: Client, tmp_path: Path  # type: ignore[no-untyped-def]
) -> None:
    tenant = prepare_world(env, fresh)
    dataset = register(env, tenant, reviewed=False)
    declared, declaration = load_declared_thresholds(EVALS / "thresholds.v2.json",
                                                     EVALS / "thresholds.v2.declaration.json")
    # API-062: the API declares the run and writes the outbox row. The relay starts the workflow by type name.
    eval_run = PgEvalAdmin(connector(env, "rf_api")).create_run(
        ctx_of(tenant, tenant.maker), dataset_id=dataset, contract_revision_id=tenant.contract_rev,
        requested_by=tenant.maker, thresholds=declared, splits=(SPLIT_HOLDOUT,),
        candidate_config={"mode": "deterministic-shadow-path"}, runtime_version="python-3.11-test",
        threshold_declaration=declaration.to_json(), external_measurements=None)
    activities = build_eval_activities(env.dsn["rf_worker"], env.dsn["rf_grader"], baseline_env(tmp_path))
    queue = "eval-" + uuid.uuid4().hex[:8]
    async with Worker(client, task_queue=queue, workflows=[EvalRunWorkflow], activities=eval_activity_functions(activities)):
        result = await client.execute_workflow(
            START_KINDS["START_EVAL_RUN"],
            {"tenant_id": str(tenant.tenant), "subject_type": "EVAL_RUN", "subject_id": str(eval_run)},
            id=f"eval-{tenant.tenant}-{eval_run}", task_queue=queue, result_type=EvalRunResult)
    state, summary, writes = admin_rows(env, "SELECT state, summary, write_count FROM eval_runs WHERE id = %s", (eval_run,))[0]
    assert result.eval_run_id == str(eval_run) and result.verdict == summary["decision_inputs"]["verdict"]
    assert state in ("COMPLETED", "INCONCLUSIVE") and writes == 0
    results = admin_rows(env, "SELECT count(*) FROM eval_results WHERE eval_run_id = %s", (eval_run,))[0][0]
    assert results > 0
    # nothing of the holdout cases travels through Temporal: the result carries two identifiers only
    assert set(vars(result)) == {"eval_run_id", "verdict"}


async def test_a_start_that_is_not_an_eval_run_is_a_typed_failure(
    env, fresh, client: Client, tmp_path: Path  # type: ignore[no-untyped-def]
) -> None:
    activities = build_eval_activities(env.dsn["rf_worker"], env.dsn["rf_grader"], baseline_env(tmp_path))
    queue = "eval-" + uuid.uuid4().hex[:8]
    async with Worker(client, task_queue=queue, workflows=[EvalRunWorkflow], activities=eval_activity_functions(activities)):
        with pytest.raises(WorkflowFailureError):
            await client.execute_workflow(
                START_KINDS["START_EVAL_RUN"], {"tenant_id": str(fresh.tenant), "subject_type": "ACTION",
                                                "subject_id": str(uuid.uuid4())},
                id=f"eval-bad-{uuid.uuid4()}", task_queue=queue)


async def test_the_scheduled_sweep_workflow_expires_and_stales_activations_per_tenant(
    env, fresh, client: Client  # type: ignore[no-untyped-def]
) -> None:
    tenant = prepare_world(env, fresh)
    run_id, _ = await asyncio.to_thread(  # run_eval drives its own event loop
        run_eval, env, tenant, register(env, tenant), thresholds=declared_thresholds(), splits=(SPLIT_HOLDOUT,))
    api, worker_store = activation_stores(env)
    soon = datetime.now(UTC) + timedelta(seconds=2)
    published = api.publish(ctx_of(tenant, tenant.checker), PublishRequest(tenant.contract_rev, run_id, soon))
    await asyncio.sleep(2.5)
    sweeper = ActivationSweepActivities(worker_store, lambda: [tenant.tenant])
    queue = "sweep-" + uuid.uuid4().hex[:8]
    async with Worker(client, task_queue=queue, workflows=[ActivationSweepWorkflow],
                      activities=activation_sweep_functions(sweeper)):
        result = await client.execute_workflow(
            ActivationSweepWorkflow.run, ActivationSweepInput(), id=f"sweep-{uuid.uuid4()}", task_queue=queue,
            result_type=ActivationSweepResult)
    assert (result.tenants, result.expired, result.failed) == (1, 1, [])
    assert admin_rows(env, "SELECT status FROM activations WHERE id = %s", (published.activation_id,)) == [("EXPIRED",)]


async def test_the_sweep_marks_a_changed_dependency_stale_and_visits_every_listed_tenant(
    env, fresh, client: Client  # type: ignore[no-untyped-def]
) -> None:
    tenant = prepare_world(env, fresh)
    run_id, _ = await asyncio.to_thread(  # run_eval drives its own event loop
        run_eval, env, tenant, register(env, tenant), thresholds=declared_thresholds(), splits=(SPLIT_HOLDOUT,))
    api, worker_store = activation_stores(env)
    published = api.publish(ctx_of(tenant, tenant.checker), PublishRequest(tenant.contract_rev, run_id, in_future()))
    with psycopg.connect(env.dsn["rf_admin"]) as c:  # a material change that no sweep has processed yet
        c.execute("UPDATE dependency_versions SET current_revision_no = 2 WHERE tenant_id = %s AND dep_type = 'PROMPT'",
                  (tenant.tenant,))
        c.commit()
    sweeper = ActivationSweepActivities(worker_store, lambda: [uuid.UUID(int=1), tenant.tenant])
    queue = "sweep-" + uuid.uuid4().hex[:8]
    async with Worker(client, task_queue=queue, workflows=[ActivationSweepWorkflow],
                      activities=activation_sweep_functions(sweeper)):
        result = await client.execute_workflow(
            ActivationSweepWorkflow.run, ActivationSweepInput(), id=f"sweep-{uuid.uuid4()}", task_queue=queue,
            result_type=ActivationSweepResult)
    assert result.stale == 1 and result.tenants >= 1
    assert admin_rows(env, "SELECT status FROM activations WHERE id = %s", (published.activation_id,)) == [("STALE",)]
