"""Run state machine: table coverage, forbidden transitions, property tests (T05, T12, T14)."""

from __future__ import annotations

from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from relayforge.domain.errors import (
    InvalidTransition,
    RevisionConflict,
    RunTerminal,
    StateConflict,
    TenantMismatch,
)
from relayforge.domain.ids import PrincipalId, RunId, TenantContext, TenantId
from relayforge.domain.run import RUN_TABLE, TERMINAL, Run, RunEvent, RunStatus
from relayforge.domain.values import ResolutionBasis, RunMode

T = TenantId(uuid4())
CTX = TenantContext(T, PrincipalId(uuid4()), "req-1")


def make(status: RunStatus = RunStatus.CREATED, **kw: object) -> Run:
    return Run(RunId(uuid4()), T, RunMode.LIVE, status=status, **kw)  # type: ignore[arg-type]


def test_run_has_17_statuses_and_5_terminal() -> None:
    assert len(RunStatus) == 17
    assert TERMINAL == {
        RunStatus.COMPLETED,
        RunStatus.FAILED,
        RunStatus.DENIED,
        RunStatus.CANCELLED,
        RunStatus.EXPIRED,
    }


def test_happy_path_to_completed() -> None:
    r = make()
    for ev in (
        RunEvent.ADMISSION_COMMITTED,
        RunEvent.WORKFLOW_STARTED,
        RunEvent.PROPOSAL_VALID,
        RunEvent.POLICY_ALLOWS,
        RunEvent.ADAPTER_RESULT,
    ):
        r = r.apply(CTX, ev, expected_control_revision=r.control_revision)
    assert r.status is RunStatus.VERIFYING
    r = r.apply(
        CTX,
        RunEvent.ALL_OUTCOMES_VERIFIED,
        expected_control_revision=r.control_revision,
        resolution_bases=[ResolutionBasis.VERIFIED],
    )
    assert r.status is RunStatus.COMPLETED and r.is_terminal()


@pytest.mark.parametrize("source", [s for s in RunStatus if s is not RunStatus.VERIFYING])
def test_only_verifying_reaches_completed(source: RunStatus) -> None:
    """STM-X-10."""
    assert all(RunStatus.COMPLETED not in r.targets for r in RUN_TABLE.rules if source in r.sources)


def test_manual_attestation_never_completes() -> None:
    r = make(RunStatus.VERIFYING)
    with pytest.raises(StateConflict):
        r.apply(
            CTX,
            RunEvent.ALL_OUTCOMES_VERIFIED,
            expected_control_revision=1,
            resolution_bases=[ResolutionBasis.VERIFIED, ResolutionBasis.MANUAL_ATTESTATION],
        )


@pytest.mark.parametrize("terminal", sorted(TERMINAL))
@pytest.mark.parametrize("event", list(RunEvent))
def test_terminal_runs_never_resurrect(terminal: RunStatus, event: RunEvent) -> None:
    """STM-X-01."""
    with pytest.raises(RunTerminal):
        make(terminal).apply(CTX, event, expected_control_revision=1)


def test_terminal_blocked_by_unresolved_effect() -> None:
    """STM-G-04, STM-X-04."""
    r = make(RunStatus.CANCEL_REQUESTED).with_unresolved_effects(1)
    with pytest.raises(StateConflict):
        r.apply(CTX, RunEvent.PENDING_EFFECTS_RESOLVED, expected_control_revision=1)
    ok = r.with_unresolved_effects(0).apply(
        CTX, RunEvent.PENDING_EFFECTS_RESOLVED, expected_control_revision=1
    )
    assert ok.status is RunStatus.CANCELLED


def test_cas_conflict_and_tenant_scope() -> None:
    r = make(RunStatus.QUEUED)
    with pytest.raises(RevisionConflict):
        r.apply(CTX, RunEvent.WORKFLOW_STARTED, expected_control_revision=7)
    other = TenantContext(TenantId(uuid4()), None, "r")
    with pytest.raises(TenantMismatch):
        r.apply(other, RunEvent.WORKFLOW_STARTED, expected_control_revision=1)


def test_multi_target_requires_explicit_choice() -> None:
    r = make(RunStatus.PAUSED, pause_requested=True)
    with pytest.raises(InvalidTransition):
        r.apply(CTX, RunEvent.RESUME_APPLIED, expected_control_revision=1)
    out = r.apply(CTX, RunEvent.RESUME_APPLIED, expected_control_revision=1, to=RunStatus.VALIDATING)
    assert out.status is RunStatus.VALIDATING and not out.pause_requested


def test_pause_in_needs_reconciliation_keeps_status() -> None:
    """STM-R-27."""
    r = make(RunStatus.NEEDS_RECONCILIATION)
    out = r.apply(CTX, RunEvent.COMMAND_PAUSE_APPLIED, expected_control_revision=1)
    assert out.status is RunStatus.NEEDS_RECONCILIATION and out.pause_requested and not out.can_dispatch()


def test_cancel_dominates_pause_and_replan_after_reconcile() -> None:
    r = make(RunStatus.EXECUTING).apply(CTX, RunEvent.COMMAND_CANCEL_APPLIED, expected_control_revision=1)
    assert r.status is RunStatus.CANCEL_REQUESTED
    with pytest.raises(InvalidTransition):
        r.apply(CTX, RunEvent.COMMAND_PAUSE_APPLIED, expected_control_revision=r.control_revision)
    nr = r.apply(CTX, RunEvent.EFFECT_UNRESOLVED, expected_control_revision=r.control_revision)
    with pytest.raises(InvalidTransition):
        nr.apply(
            CTX,
            RunEvent.RECONCILED_RESOLUTION,
            expected_control_revision=nr.control_revision,
            to=RunStatus.PLANNING,
        )
    done = nr.apply(
        CTX,
        RunEvent.RECONCILED_RESOLUTION,
        expected_control_revision=nr.control_revision,
        to=RunStatus.CANCELLED,
    )
    assert done.status is RunStatus.CANCELLED


@pytest.mark.parametrize(
    "status",
    [
        RunStatus.PAUSING,
        RunStatus.PAUSED,
        RunStatus.CANCEL_REQUESTED,
        RunStatus.NEEDS_RECONCILIATION,
        RunStatus.AWAITING_APPROVAL,
        RunStatus.VALIDATING,
        RunStatus.RETRY_WAIT,
    ],
)
def test_no_dispatch_unless_executing_and_not_paused(status: RunStatus) -> None:
    """STM-X-03."""
    assert not make(status).can_dispatch()
    assert make(RunStatus.EXECUTING).can_dispatch()
    assert not make(RunStatus.EXECUTING, pause_requested=True).can_dispatch()


def test_table_never_leaves_terminal() -> None:
    assert all(not (r.sources & TERMINAL) for r in RUN_TABLE.rules)


@given(st.lists(st.tuples(st.sampled_from(list(RunEvent)), st.sampled_from(list(RunStatus))), max_size=40))
def test_random_sequences_stay_in_table_and_terminal_is_absorbing(
    steps: list[tuple[RunEvent, RunStatus]],
) -> None:
    r = make()
    for event, to in steps:
        before = r
        try:
            r = r.apply(CTX, event, expected_control_revision=r.control_revision, to=to)
        except (StateConflict, ValueError):
            assert r == before
            continue
        assert (before.status, r.status) in RUN_TABLE.edges()
        assert r.control_revision >= before.control_revision
        if before.is_terminal():
            raise AssertionError("left a terminal status")
    if r.is_terminal():
        for event in RunEvent:
            with pytest.raises(RunTerminal):
                r.apply(CTX, event, expected_control_revision=r.control_revision)
