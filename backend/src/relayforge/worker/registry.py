"""The single place that lists the workflows and activities one worker process registers.

Other tasks add their entries here (and nowhere else), so `entrypoints/worker.py` stays a composition root.
Only registered names can run. The write capability stays unregistered until the ADR-22 list is VERIFIED
(TASK-41), so nothing in this module registers a write dispatch activity or workflow.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from relayforge.worker.activities.planner import PlannerActivities, planner_activity_functions
from relayforge.worker.activities.reconcile import ReconcileActivities
from relayforge.worker.activities.run_lifecycle import RunActivities, run_activity_functions
from relayforge.worker.activities.shadow import ShadowActivities, shadow_activity_functions
from relayforge.worker.activities.shadow_explain import (
    ShadowExplainActivities,
    shadow_explain_activity_functions,
)
from relayforge.worker.activities.validation import ValidationActivities, validation_activity_functions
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
    validation: ValidationActivities,
) -> WorkerRegistry:
    """Every collaborator is built by the composition root and passed in. Nothing is constructed here."""
    return WorkerRegistry(
        workflows=[RunWorkflow, ReconciliationWorkflow, RunRecoveryWorkflow, *VALIDATION_WORKFLOWS],
        activities=[
            reconcile.sweep,
            reconcile.recover_run,
            *run_activity_functions(run),
            *planner_activity_functions(planner),
            *shadow_activity_functions(shadow),
            *shadow_explain_activity_functions(shadow_explain),
            *validation_activity_functions(validation),
        ],
    )
