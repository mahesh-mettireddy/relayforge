"""Connector, health, activation, command, descriptor, budget, usage and layering."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from hypothesis import given
from hypothesis import strategies as st

from relayforge.domain.activation import Activation, ActivationEvent, ActivationStatus
from relayforge.domain.command import (
    CAS_OPTIONAL,
    Command,
    CommandEvent,
    CommandState,
    CommandType,
    advance_applied_seq,
    next_applicable,
    rejection_reason,
)
from relayforge.domain.connector import (
    CONNECTOR_TABLE,
    HEALTH_TABLE,
    ConnectorEvent,
    ConnectorState,
    HealthEvent,
    HealthState,
    health_satisfies_required,
)
from relayforge.domain.descriptor import AdapterDescriptor
from relayforge.domain.errors import ActivationStale, BudgetExhausted, InvalidTransition, StateConflict
from relayforge.domain.ids import (
    ActivationId,
    CapabilityId,
    CommandId,
    PrincipalId,
    RunId,
    TenantContext,
    TenantId,
)
from relayforge.domain.run import RunStatus
from relayforge.domain.values import (
    BudgetKind,
    BudgetState,
    CredentialClass,
    DataClassification,
    EffectClass,
    ExternalFencing,
    Freshness,
    IdempotencySupport,
    ReconcileSupport,
    Usage,
    UsageState,
    VerificationGuarantee,
)

T = TenantId(uuid4())
CTX = TenantContext(T, PrincipalId(uuid4()), "r")
NOW = datetime(2026, 12, 2, tzinfo=UTC)


def test_connector_cannot_skip_to_active_or_leave_revoked() -> None:
    """STM-X-11."""
    path = [
        ConnectorEvent.REVISION_REGISTERED,
        ConnectorEvent.VALIDATE_REQUESTED,
        ConnectorEvent.VALIDATION_PASSED,
        ConnectorEvent.SHADOW_READY,
        ConnectorEvent.ACTIVATION_PUBLISHED,
    ]
    s = ConnectorState.DISCONNECTED
    for ev in path:
        s = next(iter(CONNECTOR_TABLE.resolve(s, ev).targets))
    assert s is ConnectorState.ACTIVE
    for state in (
        ConnectorState.REGISTERED,
        ConnectorState.VALIDATING,
        ConnectorState.VALIDATED,
        ConnectorState.FAILED,
    ):
        with pytest.raises(InvalidTransition):
            CONNECTOR_TABLE.resolve(state, ConnectorEvent.ACTIVATION_PUBLISHED)
    for ev in ConnectorEvent:
        with pytest.raises(StateConflict):
            CONNECTOR_TABLE.resolve(ConnectorState.REVOKED, ev)


def test_health_unknown_is_not_healthy() -> None:
    assert not health_satisfies_required(HealthState.UNKNOWN)
    assert not health_satisfies_required(HealthState.UNAVAILABLE)
    assert HEALTH_TABLE.resolve(HealthState.HEALTHY, HealthEvent.PROBE_STALE).targets == {HealthState.UNKNOWN}
    with pytest.raises(InvalidTransition):
        HEALTH_TABLE.resolve(HealthState.UNKNOWN, HealthEvent.PROBE_PARTIAL)


def act(status: ActivationStatus = ActivationStatus.ACTIVE) -> Activation:
    return Activation(ActivationId(uuid4()), T, b"a" * 32, NOW + timedelta(days=1), status=status)


def test_activation_effective_status_and_no_resurrection() -> None:
    a = act()
    assert a.effective_status(NOW, b"a" * 32) is ActivationStatus.ACTIVE
    assert a.effective_status(NOW, b"b" * 32) is ActivationStatus.STALE
    assert a.effective_status(NOW + timedelta(days=2), b"a" * 32) is ActivationStatus.EXPIRED
    with pytest.raises(ActivationStale):
        a.require_effective(NOW, b"b" * 32)
    stale = a.apply(CTX, ActivationEvent.DEPENDENCY_CHANGED, expected_revision=1)
    assert stale.effective_status(NOW, b"a" * 32) is ActivationStatus.STALE
    for dead in (ActivationStatus.REVOKED, ActivationStatus.EXPIRED):
        for ev in ActivationEvent:
            with pytest.raises(StateConflict):
                act(dead).apply(CTX, ev, expected_revision=1)
    with pytest.raises(InvalidTransition):
        stale.apply(CTX, ActivationEvent.DEPENDENCY_CHANGED, expected_revision=2)


def cmd(seq: int, state: CommandState = CommandState.PERSISTED) -> Command:
    return Command(CommandId(uuid4()), T, RunId(uuid4()), CommandType.PAUSE, seq, state)


def test_command_delivery_vs_application() -> None:
    c = cmd(1).apply_event(CTX, CommandEvent.RELAY_ACKNOWLEDGED)
    assert c.state is CommandState.DELIVERED
    assert c.apply_event(CTX, CommandEvent.APPLIED).state is CommandState.APPLIED
    assert (
        cmd(1).apply_event(CTX, CommandEvent.APPLIED).state is CommandState.APPLIED
    )  # applied before late ack
    with pytest.raises(ValueError):
        c.apply_event(CTX, CommandEvent.REJECTED)
    done = c.apply_event(CTX, CommandEvent.REJECTED, reason_code="RUN_TERMINAL")
    for ev in CommandEvent:  # STM-X-13
        with pytest.raises(StateConflict):
            done.apply_event(CTX, ev, reason_code="x")


def test_command_sequence_order() -> None:
    pending = [cmd(3), cmd(2)]
    assert next_applicable(0, pending) is None
    assert next_applicable(1, pending) is pending[1]
    assert advance_applied_seq(1, 2) == 2
    with pytest.raises(StateConflict):
        advance_applied_seq(1, 3)
    with pytest.raises(StateConflict):
        advance_applied_seq(2, 2)


def test_command_rules() -> None:
    assert CAS_OPTIONAL == {CommandType.PAUSE, CommandType.CANCEL, CommandType.REVOKE_CAPABILITY}
    for c in CommandType:
        assert rejection_reason(c, RunStatus.COMPLETED) == "RUN_TERMINAL"
    assert rejection_reason(CommandType.PAUSE, RunStatus.CANCEL_REQUESTED) == "CANCEL_IN_PROGRESS"
    assert rejection_reason(CommandType.PAUSE, RunStatus.PAUSED) is None
    assert rejection_reason(CommandType.PAUSE, RunStatus.EXECUTING) is None
    assert rejection_reason(CommandType.RESUME, RunStatus.EXECUTING) == "INVALID_FOR_STATUS"
    assert rejection_reason(CommandType.RESUME, RunStatus.NEEDS_RECONCILIATION, pause_requested=True) is None
    assert rejection_reason(CommandType.REPLAN, RunStatus.EXECUTING) == "INVALID_FOR_STATUS"
    assert rejection_reason(CommandType.CANCEL, RunStatus.RETRY_WAIT) is None


def test_command_type_list_is_the_eight_steering_commands() -> None:
    assert {c.value for c in CommandType} == {
        "PAUSE",
        "RESUME",
        "CANCEL",
        "CLARIFY",
        "REVISE_GOAL",
        "REPLAN",
        "REVOKE_CAPABILITY",
        "ADJUST_BUDGET",
    }


def desc(**kw: object) -> AdapterDescriptor:
    base: dict[str, object] = dict(
        adapter_id="a",
        adapter_version="1",
        capability_id=CapabilityId(uuid4()),
        capability_key="k",
        capability_version=1,
        input_schema={},
        output_schema={},
        effect_class=EffectClass.WRITE,
        side_effect_semantics="s",
        resource_resolver="r",
        data_classification=DataClassification.INTERNAL,
        credential_requirements={},
        egress_requirements={},
        permission_scopes=("x",),
        idempotency_support=IdempotencySupport.KEY,
        reconcile_support=ReconcileSupport.LOOKUP_BY_IDEMPOTENCY_KEY,
        absence_is_authoritative=False,
        external_fencing=ExternalFencing.NONE,
        verification_capability_id=CapabilityId(uuid4()),
        verification_guarantee=VerificationGuarantee.INDEPENDENT_CREDENTIAL,
        expected_invariant={},
        credential_class=CredentialClass.WRITE,
        freshness=Freshness.NONE,
        concurrency_limit=1,
        timeout_ms=1000,
        retry_policy={},
        health_method="h",
        validation_method="v",
    )
    base.update(kw)
    return AdapterDescriptor(**base)  # type: ignore[arg-type]


def test_descriptor_invariants() -> None:
    assert desc()
    own = CapabilityId(uuid4())
    with pytest.raises(ValueError, match="verifies itself"):
        desc(capability_id=own, verification_capability_id=own)
    with pytest.raises(ValueError, match="READ capability"):
        desc(effect_class=EffectClass.READ, verification_capability_id=None)
    with pytest.raises(ValueError, match="separate READ"):
        desc(verification_capability_id=None)
    with pytest.raises(ValueError, match="absence"):
        desc(absence_is_authoritative=True, reconcile_support=ReconcileSupport.NONE)
    with pytest.raises(AttributeError):
        desc().adapter_id = "x"  # type: ignore[misc]
    assert desc(
        effect_class=EffectClass.READ,
        credential_class=CredentialClass.READ,
        verification_capability_id=None,
    )


def test_budget_state() -> None:
    b = BudgetState(BudgetKind.TOKENS, Decimal(100))
    b = b.reserve(Decimal(60))
    with pytest.raises(BudgetExhausted):
        b.reserve(Decimal(41))
    b = b.settle(Decimal(60), Decimal(70))  # overrun recorded
    assert b.consumed == 70 and b.reserved == 0
    with pytest.raises(ValueError):
        b.with_limit(Decimal(60), Decimal(500))
    with pytest.raises(ValueError):
        b.with_limit(Decimal(600), Decimal(500))
    assert b.with_limit(Decimal(80), Decimal(500)).limit == 80


@given(
    st.integers(0, 1000),
    st.lists(st.integers(0, 200), max_size=20),
)
def test_budget_never_exceeds_limit(limit: int, amounts: list[int]) -> None:
    b = BudgetState(BudgetKind.STEPS, Decimal(limit))
    for a in amounts:
        if b.can_reserve(Decimal(a)):
            b = b.reserve(Decimal(a))
        assert b.reserved + b.consumed <= b.limit


def test_usage_unknown_is_not_zero() -> None:
    u = Usage.unknown()
    assert u.input_tokens is None
    with pytest.raises(ValueError):
        Usage(0, UsageState.UNKNOWN, None, UsageState.UNKNOWN, None, None, UsageState.UNKNOWN)
    with pytest.raises(ValueError):
        Usage(None, UsageState.ACTUAL, None, UsageState.UNKNOWN, None, None, UsageState.UNKNOWN)
    with pytest.raises(ValueError):
        Usage(1, UsageState.ACTUAL, 1, UsageState.ACTUAL, Decimal(1), None, UsageState.ACTUAL)
    assert Usage(1, UsageState.ACTUAL, 1, UsageState.ACTUAL, Decimal("0.01"), "USD", UsageState.ESTIMATED)
