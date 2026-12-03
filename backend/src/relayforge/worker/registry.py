"""The single place that lists the workflows and activities one worker process registers.

Other tasks add their entries here (and nowhere else), so `entrypoints/worker.py` stays a composition root.
Only registered names can run. The write capability stays unregistered until the ADR-22 list is VERIFIED
(TASK-41): `dispatch.action` is added only when the caller passes an open `GateResult` whose verified list is
the whole required list. Without it the reconcile activities (reads and verification only) are registered and
nothing in this module can send a write.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from relayforge.forge.write_gate import REQUIRED_TESTS, GateResult
from relayforge.worker.activities.activation_sweep import (
    ActivationSweepActivities,
    activation_sweep_functions,
)
from relayforge.worker.activities.deterministic import (
    DeterministicActivities,
    deterministic_activity_functions,
)
from relayforge.worker.activities.dispatch import (
    DispatchActivities,
    dispatch_activity_functions,
    reconcile_activity_functions,
)
from relayforge.worker.activities.eval_run import EvalActivities, eval_activity_functions
from relayforge.worker.activities.planner import PlannerActivities, planner_activity_functions
from relayforge.worker.activities.reconcile import ReconcileActivities
from relayforge.worker.activities.run_lifecycle import RunActivities, run_activity_functions
from relayforge.worker.activities.shadow import ShadowActivities, shadow_activity_functions
from relayforge.worker.activities.shadow_explain import (
    ShadowExplainActivities,
    shadow_explain_activity_functions,
)
from relayforge.worker.activities.validation import ValidationActivities, validation_activity_functions
from relayforge.worker.workflows.action_reconciliation import WORKFLOWS as ACTION_RECONCILIATION_WORKFLOWS
from relayforge.worker.workflows.activation_sweep import WORKFLOWS as ACTIVATION_SWEEP_WORKFLOWS
from relayforge.worker.workflows.eval_run import WORKFLOWS as EVAL_RUN_WORKFLOWS
from relayforge.worker.workflows.reconciliation import ReconciliationWorkflow, RunRecoveryWorkflow
from relayforge.worker.workflows.run import RunWorkflow
from relayforge.worker.workflows.validation import WORKFLOWS as VALIDATION_WORKFLOWS


@dataclass(frozen=True)
class WorkerRegistry:
    workflows: list[type] = field(default_factory=list)
    activities: list[Callable[..., object]] = field(default_factory=list)


def build_registry(
    *,
    reconcile: ReconcileActivities,
    run: RunActivities,
    planner: PlannerActivities,
    shadow: ShadowActivities,
    shadow_explain: ShadowExplainActivities,
    deterministic: DeterministicActivities,
    validation: ValidationActivities,
    eval_run: EvalActivities,
    activation: ActivationSweepActivities,
    actions: DispatchActivities,
    write_gate: GateResult | None = None,
) -> WorkerRegistry:
    """Every collaborator is built by the composition root and passed in. Nothing is constructed here.

    `write_gate` is the result of `forge.write_gate.check_write_gate`. Only a gate that is open for the whole
    required list adds `dispatch.action` (ADR-22, TASK-41)."""
    write_open = (
        write_gate is not None and write_gate.is_open and set(write_gate.verified) == set(REQUIRED_TESTS)
    )
    return WorkerRegistry(
        workflows=[
            RunWorkflow,
            ReconciliationWorkflow,
            RunRecoveryWorkflow,
            *VALIDATION_WORKFLOWS,
            *EVAL_RUN_WORKFLOWS,
            *ACTION_RECONCILIATION_WORKFLOWS,
            *ACTIVATION_SWEEP_WORKFLOWS,
        ],
        activities=[
            reconcile.sweep,
            reconcile.recover_run,
            *run_activity_functions(run),
            *planner_activity_functions(planner),
            *shadow_activity_functions(shadow),
            *shadow_explain_activity_functions(shadow_explain),
            *deterministic_activity_functions(deterministic),
            *validation_activity_functions(validation),
            *eval_activity_functions(eval_run),
            *activation_sweep_functions(activation),
            *(dispatch_activity_functions(actions) if write_open else reconcile_activity_functions(actions)),
        ],
    )
