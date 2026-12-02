"""Action, approval and reservation machines (T09, T12, T13)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from relayforge.domain.action import ACTION_TABLE, TERMINAL, Action, ActionEvent, ActionStatus
from relayforge.domain.approval import Approval, ApprovalStatus
from relayforge.domain.errors import (
    ApprovalExpired,
    ApprovalNotPending,
    ApprovalStale,
    ModeForbidsWrite,
    ResourceConflict,
    RevisionConflict,
    SelfApproval,
    StateConflict,
)
from relayforge.domain.ids import ActionId, ApprovalId, PrincipalId, RunId, TenantContext, TenantId
from relayforge.domain.reservation import ReleaseBasis, Reservation, ReservationState
from relayforge.domain.run import RunStatus
from relayforge.domain.values import EffectClass, IdempotencySupport, RunMode

T = TenantId(uuid4())
CTX = TenantContext(T, PrincipalId(uuid4()), "r")
NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
H = b"\x01" * 32
DV = b"\x02" * 32


def act(
    status: ActionStatus, mode: RunMode = RunMode.LIVE, effect: EffectClass = EffectClass.WRITE
) -> Action:
    return Action(ActionId(uuid4()), T, RunId(uuid4()), mode, effect, IdempotencySupport.KEY, status=status)


def run_ok(a: Action, event: ActionEvent, **kw: object) -> Action:
    return a.apply(CTX, event, expected_revision=a.revision, **kw)  # type: ignore[arg-type]


def test_action_has_12_statuses() -> None:
    assert len(ActionStatus) == 12


def test_full_write_path() -> None:
    a = Action.propose(
        CTX, ActionId(uuid4()), RunId(uuid4()), RunMode.LIVE, EffectClass.WRITE, IdempotencySupport.KEY
    )
    for ev in (
        ActionEvent.VALIDATED,
        ActionEvent.POLICY_ALLOW,
        ActionEvent.INTENT_PERSIST,
        ActionEvent.DISPATCH_CLAIMED,
    ):
        a = run_ok(a, ev, run_status=RunStatus.EXECUTING)
    assert a.status is ActionStatus.DISPATCHING and a.attempt_count == 1
    a = run_ok(a, ActionEvent.VERIFIED, to=ActionStatus.VERIFIED_SUCCESS)
    assert a.is_terminal()


@pytest.mark.parametrize("terminal", sorted(TERMINAL))
@pytest.mark.parametrize("event", list(ActionEvent))
def test_terminal_actions_are_final(terminal: ActionStatus, event: ActionEvent) -> None:
    """STM-X-06."""
    with pytest.raises(StateConflict):
        run_ok(act(terminal), event)


def test_unknown_outcome_never_retries_automatically() -> None:
    """STM-X-07."""
    targets = {t for r in ACTION_TABLE.rules if ActionStatus.OUTCOME_UNKNOWN in r.sources for t in r.targets}
    assert targets == {ActionStatus.VERIFIED_SUCCESS, ActionStatus.VERIFIED_NO_EFFECT, ActionStatus.FAILED}


@pytest.mark.parametrize("mode", [RunMode.SHADOW, RunMode.DRY_RUN])
@pytest.mark.parametrize("event", [ActionEvent.INTENT_PERSIST, ActionEvent.DISPATCH_CLAIMED])
def test_shadow_and_dry_run_cannot_claim_writes(mode: RunMode, event: ActionEvent) -> None:
    """STM-G-06, STM-X-12."""
    start = ActionStatus.AUTHORIZED if event is ActionEvent.INTENT_PERSIST else ActionStatus.INTENT_RECORDED
    with pytest.raises(ModeForbidsWrite):
        run_ok(act(start, mode), event, run_status=RunStatus.EXECUTING)
    # reads are fine
    assert run_ok(act(start, mode, EffectClass.READ), event, run_status=RunStatus.EXECUTING)


@pytest.mark.parametrize("run_status", [s for s in RunStatus if s is not RunStatus.EXECUTING])
def test_claim_needs_executing_run(run_status: RunStatus) -> None:
    """STM-X-03."""
    with pytest.raises(StateConflict):
        run_ok(act(ActionStatus.INTENT_RECORDED), ActionEvent.DISPATCH_CLAIMED, run_status=run_status)
    with pytest.raises(StateConflict):
        run_ok(
            act(ActionStatus.INTENT_RECORDED),
            ActionEvent.DISPATCH_CLAIMED,
            run_status=RunStatus.EXECUTING,
            run_pause_requested=True,
        )


def test_claim_needs_effective_approval_when_required() -> None:
    """STM-X-02."""
    with pytest.raises(ApprovalStale):
        run_ok(
            act(ActionStatus.INTENT_RECORDED),
            ActionEvent.DISPATCH_CLAIMED,
            run_status=RunStatus.EXECUTING,
            approval_required=True,
            approval_effective_ok=False,
        )


def test_cancel_before_claim_only() -> None:
    assert (
        run_ok(act(ActionStatus.INTENT_RECORDED), ActionEvent.CANCEL_BEFORE_CLAIM).status
        is ActionStatus.CANCELLED
    )
    with pytest.raises(StateConflict):
        run_ok(act(ActionStatus.INTENT_RECORDED), ActionEvent.CANCEL_BEFORE_CLAIM, claimed=True)
    with pytest.raises(StateConflict):
        run_ok(act(ActionStatus.DISPATCHING), ActionEvent.CANCEL_BEFORE_CLAIM)


def test_retry_after_definitive_failure_reuses_logical_action() -> None:
    a = act(ActionStatus.DISPATCHING)
    b = run_ok(a, ActionEvent.DEFINITIVE_FAILURE, to=ActionStatus.INTENT_RECORDED)
    assert b.id == a.id and b.status is ActionStatus.INTENT_RECORDED


def test_action_cas_and_tenant() -> None:
    a = act(ActionStatus.PROPOSED)
    with pytest.raises(RevisionConflict):
        a.apply(CTX, ActionEvent.VALIDATED, expected_revision=9)
    with pytest.raises(Exception, match="not found"):
        a.apply(TenantContext(TenantId(uuid4()), None, "x"), ActionEvent.VALIDATED, expected_revision=1)


@given(
    st.lists(st.tuples(st.sampled_from(list(ActionEvent)), st.sampled_from(list(ActionStatus))), max_size=30)
)
def test_action_random_walk_respects_table(steps: list[tuple[ActionEvent, ActionStatus]]) -> None:
    a = act(ActionStatus.PROPOSED)
    for ev, to in steps:
        before = a
        try:
            a = a.apply(CTX, ev, expected_revision=a.revision, to=to, run_status=RunStatus.EXECUTING)
        except StateConflict:
            assert a == before
            continue
        except (ModeForbidsWrite, ApprovalStale):
            continue
        assert (before.status, a.status) in ACTION_TABLE.edges()
        assert not before.is_terminal()
        assert a.revision == before.revision + 1


# ---- approvals ----------------------------------------------------------------------------


def appr(status: ApprovalStatus = ApprovalStatus.PENDING, maker: PrincipalId | None = None) -> Approval:
    return Approval(
        ApprovalId(uuid4()),
        T,
        ActionId(uuid4()),
        maker or PrincipalId(uuid4()),
        H,
        DV,
        NOW + timedelta(hours=1),
        status=status,
    )


def decide(a: Approval, **kw: object) -> Approval:
    args: dict[str, object] = dict(
        reviewer=PrincipalId(uuid4()),
        approve=True,
        expected_revision=a.revision,
        action_hash=H,
        now=NOW,
        current_dependency_hash=DV,
    )
    args.update(kw)
    return a.decide(CTX, **args)  # type: ignore[arg-type]


def test_approval_has_6_statuses() -> None:
    assert len(ApprovalStatus) == 6


def test_approve_then_consume_once() -> None:
    a = decide(appr())
    assert a.status is ApprovalStatus.APPROVED
    c = a.consume(
        CTX,
        logical_action_id=a.action_id,
        action_hash=H,
        expected_revision=a.revision,
        now=NOW,
        current_dependency_hash=DV,
    )
    assert c.status is ApprovalStatus.CONSUMED and c.consumed_logical_action_id == a.action_id
    with pytest.raises(ApprovalNotPending):
        c.consume(
            CTX,
            logical_action_id=a.action_id,
            action_hash=H,
            expected_revision=c.revision,
            now=NOW,
            current_dependency_hash=DV,
        )
    assert c.can_reuse_for_retry(
        logical_action_id=a.action_id, action_hash=H, now=NOW, current_dependency_hash=DV
    )
    assert not c.can_reuse_for_retry(
        logical_action_id=ActionId(uuid4()), action_hash=H, now=NOW, current_dependency_hash=DV
    )


def test_self_approval_refused() -> None:
    maker = PrincipalId(uuid4())
    with pytest.raises(SelfApproval):
        decide(appr(maker=maker), reviewer=maker)


def test_decision_guards() -> None:
    a = appr()
    with pytest.raises(RevisionConflict):
        decide(a, expected_revision=5)
    with pytest.raises(ApprovalStale):
        decide(a, action_hash=b"\x09" * 32)
    with pytest.raises(ApprovalStale):
        decide(a, current_dependency_hash=b"\x03" * 32)
    with pytest.raises(ApprovalExpired):
        decide(a, now=NOW + timedelta(hours=2))
    with pytest.raises(ValueError):
        decide(a, approve=False)
    assert decide(a, approve=False, reason="no").status is ApprovalStatus.REJECTED


@pytest.mark.parametrize("dead", [ApprovalStatus.REJECTED, ApprovalStatus.EXPIRED, ApprovalStatus.REVOKED])
def test_dead_approvals_never_come_back(dead: ApprovalStatus) -> None:
    """STM-X-08."""
    a = appr(dead)
    with pytest.raises(ApprovalNotPending):
        decide(a)
    with pytest.raises(StateConflict):
        a.invalidate()
    with pytest.raises(StateConflict):
        a.revoke(CTX, expected_revision=1, reason="x")


def test_effective_status_combines_expiry_and_dependencies() -> None:
    a = decide(appr())
    assert a.effective_status(NOW, DV) is ApprovalStatus.APPROVED
    assert a.effective_status(NOW + timedelta(hours=1), DV) is ApprovalStatus.EXPIRED
    assert a.effective_status(NOW, b"\x07" * 32) is ApprovalStatus.REVOKED
    assert a.invalidate().reason_code == "DEPENDENCY_CHANGED"


def test_revoke_after_consume_blocks_retry() -> None:
    a = decide(appr())
    c = a.consume(
        CTX,
        logical_action_id=a.action_id,
        action_hash=H,
        expected_revision=a.revision,
        now=NOW,
        current_dependency_hash=DV,
    )
    r = c.revoke(CTX, expected_revision=c.revision, reason="stop")
    assert r.status is ApprovalStatus.REVOKED
    assert not r.can_reuse_for_retry(
        logical_action_id=a.action_id, action_hash=H, now=NOW, current_dependency_hash=DV
    )


# ---- reservations -------------------------------------------------------------------------


def test_reservation_fencing_generation_increases_and_expiry_never_frees() -> None:
    r = Reservation(T, "k")
    a1, a2 = ActionId(uuid4()), ActionId(uuid4())
    h1 = r.acquire(CTX, a1)
    assert h1.generation == 1 and h1.state is ReservationState.HELD
    with pytest.raises(ResourceConflict):
        h1.acquire(CTX, a2)
    q = h1.quarantine()
    with pytest.raises(ResourceConflict):
        q.acquire(CTX, a2)
    with pytest.raises(StateConflict):
        q.release(CTX, ReleaseBasis.KNOWN_NOT_SENT, generation=1)
    with pytest.raises(ResourceConflict):
        q.release(CTX, ReleaseBasis.AUTHORIZED_RESOLUTION, generation=0)
    freed = q.release(CTX, ReleaseBasis.VERIFIED_NO_EFFECT, generation=1)
    assert freed.acquire(CTX, a2).generation == 2
