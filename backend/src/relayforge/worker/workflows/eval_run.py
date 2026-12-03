"""Evaluation run workflow (TASK-28, API-062). Workflow type name `EvalRunWorkflow`.

Started by the outbox relay (kind START_EVAL_RUN, subject EVAL_RUN) under the workflow ID the API wrote. The
relay sends `tenant_id`, `subject_type`, `subject_id` (the eval run) and optionally `run_id`, `ref_id`,
`command_id`. Deterministic: every effect is the `eval.run_cases` activity, called by name, which runs
the cases
through the frozen shadow path and grades them. The activity holds the grader credential. This workflow holds
none, and it carries identifiers and the verdict only: never case content, expected outcomes or holdout data.

The activity resumes: a case that already has a stored result is never run or written again, so a retry after
a worker crash does not double count. A duplicate start is rejected by the relay's workflow ID policy.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

EVAL_RUN_WORKFLOW_TYPE = "EvalRunWorkflow"
EVAL_RUN_ACTIVITY = "eval.run_cases"


@dataclass
class EvalRunStart:
    tenant_id: str
    subject_type: str = "EVAL_RUN"
    subject_id: str = ""
    ref_id: str | None = None
    run_id: str | None = None
    command_id: str | None = None


@dataclass
class EvalRunActivityInput:
    """Same fields as `worker.activities.eval_run.EvalRunInput`."""

    tenant_id: str
    eval_run_id: str
    request_id: str
    principal_id: str | None = None
    trace_id: str | None = None


@dataclass
class EvalRunResult:
    eval_run_id: str
    verdict: str


_TIMEOUT = timedelta(minutes=30)
_RETRY = RetryPolicy(
    maximum_attempts=3,
    initial_interval=timedelta(seconds=2),
    non_retryable_error_types=["NOT_FOUND", "STATE_CONFLICT", "ConfigError"],
)


@workflow.defn(name=EVAL_RUN_WORKFLOW_TYPE)
class EvalRunWorkflow:
    @workflow.run
    async def run(self, inp: EvalRunStart) -> EvalRunResult:
        if inp.subject_type != "EVAL_RUN" or not inp.subject_id:
            raise ApplicationError(
                "an evaluation start names an EVAL_RUN subject", type="BAD_START", non_retryable=True
            )
        info = workflow.info()
        try:
            report: dict[str, object] = await workflow.execute_activity(
                EVAL_RUN_ACTIVITY,
                EvalRunActivityInput(inp.tenant_id, inp.subject_id, f"wf:{info.workflow_id}"),
                result_type=dict,
                start_to_close_timeout=_TIMEOUT,
                retry_policy=_RETRY,
            )
        except ActivityError as exc:
            raise ApplicationError(
                "the evaluation run did not finish", type="EVAL_RUN_FAILED", non_retryable=True
            ) from exc
        decision = report.get("decision_inputs")
        verdict = str(decision.get("verdict")) if isinstance(decision, dict) else "UNKNOWN"
        return EvalRunResult(inp.subject_id, verdict)


WORKFLOWS = [EvalRunWorkflow]
