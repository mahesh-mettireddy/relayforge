"""Pure checks of the run workflow core: decisions, payload contracts, determinism and the registry."""
import ast
import dataclasses
from pathlib import Path
from typing import Any

import pytest

from relayforge.infrastructure.outbox.ids import run_workflow_id
from relayforge.infrastructure.outbox.relay import SIGNAL_KINDS, START_KINDS
from relayforge.worker.activities import planner
from relayforge.worker.activities.activation_sweep import ActivationSweepActivities
from relayforge.worker.activities.deterministic import DeterministicActivities
from relayforge.worker.activities.dispatch import DispatchActivities
from relayforge.worker.activities.eval_run import EvalActivities
from relayforge.worker.activities.planner import PlannerActivities, PlannerResult
from relayforge.worker.activities.reconcile import ReconcileActivities, ReconcileConfig
from relayforge.worker.activities.run_lifecycle import UNHANDLED_PROPOSALS, RunActivities, _reason, decide
from relayforge.worker.activities.shadow import ShadowActivities
from relayforge.worker.activities.shadow_explain import ShadowExplainActivities
from relayforge.worker.activities.validation import ValidationActivities
from relayforge.worker.registry import build_registry
from relayforge.worker.workflows import run as run_module
from relayforge.worker.workflows.run import PlannerReply, RunWorkflow, expected_workflow_id

WORKFLOW_SOURCE = Path(run_module.__file__)


@pytest.mark.parametrize(
    ("outcome", "retryable", "expected"),
    [
        ("PROPOSAL_FINISH", False, "FINISH"),
        ("CONTEXT_STALE", True, "REPLAN"),
        ("MODEL_TIMEOUT", True, "RETRY"),
        ("MODEL_RATE_LIMITED", True, "RETRY"),
        ("MODEL_UNAVAILABLE", False, None),  # surfaced as a failure, never replaced by a plan
        ("CONTEXT_BUDGET_EXCEEDED", False, None),
        ("PRIVACY_BLOCKED", False, None),
        ("ANYTHING_ELSE", False, None),
        ("BUDGET_EXHAUSTED", False, None),  # the planner refused the token reservation: no call was made
        ("PROPOSAL_ACTION", False, None),  # no consumer yet: fails closed with a typed reason
        ("PROPOSAL_CLARIFY", False, None),
        ("PROPOSAL_REPLAN", False, None),
        ("PROPOSAL_ACTION", True, None),  # a proposal is never retried as if it were a failure
    ],
)
def test_planner_outcomes_map_to_one_decision(outcome: str, retryable: bool, expected: str | None) -> None:
    assert decide(outcome, retryable) == expected


def test_only_a_well_formed_code_becomes_a_failure_reason() -> None:
    assert _reason("MODEL_UNAVAILABLE") == "MODEL_UNAVAILABLE"
    assert _reason("free text with PII") == "PLANNER_OUTCOME_UNKNOWN"
    assert _reason("A" * 65) == "PLANNER_OUTCOME_UNKNOWN"


def test_unconsumed_proposal_kinds_fail_with_a_typed_reason() -> None:
    assert _reason("PROPOSAL_ACTION") == "PROPOSAL_ACTION_NOT_ENABLED"
    assert _reason("PROPOSAL_CLARIFY") == "PROPOSAL_CLARIFY_NOT_ENABLED"
    assert _reason("PROPOSAL_REPLAN") == "PROPOSAL_REPLAN_NOT_ENABLED"
    assert set(UNHANDLED_PROPOSALS) | {"PROPOSAL_FINISH"} == {
        planner.PROPOSAL_ACTION, planner.PROPOSAL_CLARIFY, planner.PROPOSAL_FINISH, planner.PROPOSAL_REPLAN,
    }  # fmt: skip


def test_the_workflow_id_equation_matches_the_relay() -> None:
    import uuid

    t, r = uuid.uuid4(), uuid.uuid4()
    assert expected_workflow_id(str(t), str(r)) == run_workflow_id(t, r)


def test_the_workflow_type_and_signal_names_match_what_the_relay_sends() -> None:
    assert START_KINDS["START_RUN"] == run_module.RUN_WORKFLOW_TYPE
    defn: Any = RunWorkflow.__temporal_workflow_definition  # type: ignore[attr-defined]
    assert defn.name == "RunWorkflow"
    assert set(SIGNAL_KINDS.values()) <= set(defn.signals)


def test_planner_reply_is_json_compatible_with_the_planner_result() -> None:
    assert {f.name for f in dataclasses.fields(PlannerReply)} == {f.name for f in dataclasses.fields(PlannerResult)}


def test_workflow_code_has_no_nondeterministic_or_io_imports() -> None:
    tree = ast.parse(WORKFLOW_SOURCE.read_text(encoding="utf-8"))
    imported = {
        (n.module or "") if isinstance(n, ast.ImportFrom) else a.name
        for n in ast.walk(tree)
        if isinstance(n, ast.Import | ast.ImportFrom)
        for a in (n.names if isinstance(n, ast.Import) else [None])
    }
    forbidden = {"random", "time", "uuid", "psycopg", "socket", "os", "httpx", "requests", "sqlalchemy"}
    assert not {m.split(".")[0] for m in imported} & forbidden
    assert not any(m.startswith("relayforge.infrastructure") for m in imported)
    source = WORKFLOW_SOURCE.read_text(encoding="utf-8")
    for call in ("datetime.now", "datetime.utcnow", "time.time(", "random.", "uuid.uuid4"):
        assert call not in source.replace("workflow.uuid4", "")


def test_the_registry_lists_the_run_workflow_and_no_write_dispatch() -> None:
    reg = build_registry(
        reconcile=ReconcileActivities("dsn", None, ReconcileConfig("q")),  # type: ignore[arg-type]
        run=RunActivities("dsn"),
        planner=PlannerActivities(object(), object(), object(), budget=object()),  # type: ignore[arg-type]
        shadow=ShadowActivities(object(), object(), object()),  # type: ignore[arg-type]
        shadow_explain=ShadowExplainActivities("dsn", object(), object()),  # type: ignore[arg-type]
        deterministic=DeterministicActivities("dsn"),
        validation=ValidationActivities("dsn", object()),  # type: ignore[arg-type]
        eval_run=EvalActivities(object(), object(), object()),  # type: ignore[arg-type]
        activation=ActivationSweepActivities(object(), list),
        actions=DispatchActivities(object()),  # type: ignore[arg-type]
    )
    wf = {w.__temporal_workflow_definition.name for w in reg.workflows}  # type: ignore[attr-defined]
    acts = {a.__temporal_activity_definition.name for a in reg.activities}  # type: ignore[attr-defined]
    assert wf == {
        "RunWorkflow", "ReconciliationWorkflow", "RunRecoveryWorkflow", "ValidationWorkflow",
        "EvalRunWorkflow", "ActionReconciliationWorkflow", "ActivationSweepWorkflow",
    }  # fmt: skip
    assert {"eval.run_cases", "activation.list_tenants", "activation.sweep"} <= acts
    assert {"dispatch.reconcile", "dispatch.reconcile_request"} <= acts  # reads and verification only
    assert "dispatch.action" not in acts  # the ADR-22 gate is closed by default
    assert {"run.apply_pending_commands", "planner.plan_next", "reconcile_sweep", "recover_run"} <= acts
    assert {"shadow.run_comparison", "shadow.explain_unmatched"} <= acts
    assert {"validation.prepare", "validation.run_checks", "validation.finalize"} <= acts
    assert len(acts) == len(reg.activities)  # no duplicate registration
    assert not [a for a in acts if "write" in a]  # the write capability stays unregistered
