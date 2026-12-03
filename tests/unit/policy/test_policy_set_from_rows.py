"""Stored policy rule documents become an immutable PolicySet (PORT-06). A rule that can not be read is refused."""
import uuid

import pytest

from relayforge.domain.ids import CapabilityId, PrincipalId, TenantId
from relayforge.domain.policy import PolicyEffect, PolicyInput, Verdict, evaluate
from relayforge.domain.values import EffectClass, RunMode
from relayforge.infrastructure.policy import policy_set_from_rows

TENANT, CAP, PRINCIPAL = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def rule(rule_id: str, effect: str, **selectors: object) -> dict[str, object]:
    return {"rule_id": rule_id, "effect": effect, **selectors}


ALLOW = rule("allow", "ALLOW", capabilities=[str(CAP)], destinations=["d"], data_classes=["internal"])


def decide(
    rules: list[dict[str, object]], *, mode: RunMode = RunMode.LIVE, destination: str = "d",
    effect: EffectClass = EffectClass.WRITE,
) -> Verdict:
    policy = policy_set_from_rows(TENANT, 3, rules)
    return evaluate(policy, PolicyInput(
        TenantId(TENANT), PrincipalId(PRINCIPAL), TenantId(TENANT), frozenset({CapabilityId(CAP)}), CapabilityId(CAP),
        effect, mode, destination, "internal")).verdict


def test_selectors_and_effects_are_read_from_the_stored_document() -> None:
    policy = policy_set_from_rows(TENANT, 3, [rule("m", "ALLOW", capabilities=[str(CAP)], destinations=["d"],
                                                   data_classes=["pii"], modes=["live"], effects=["WRITE"])])
    only = policy.rules[0]
    assert policy.version == 3 and only.effect is PolicyEffect.ALLOW
    assert only.capabilities == frozenset({CapabilityId(CAP)}) and only.modes == frozenset({RunMode.LIVE})
    assert only.effects == frozenset({EffectClass.WRITE}) and only.data_classes == frozenset({"pii"})


def test_the_three_outcomes_and_the_default_deny() -> None:
    approval = {**ALLOW, "rule_id": "approve", "effect": "APPROVAL"}
    assert decide([ALLOW]) is Verdict.ALLOW
    assert decide([ALLOW, approval]) is Verdict.APPROVAL_REQUIRED
    assert decide([]) is Verdict.DENY
    assert decide([ALLOW], destination="other") is Verdict.DENY


def test_a_hard_deny_beats_allow_and_approval_in_any_order() -> None:
    approval = {**ALLOW, "rule_id": "approve", "effect": "APPROVAL"}
    hard = rule("hard", "HARD_DENY", destinations=["d"])
    for rules in ([ALLOW, hard], [hard, ALLOW], [approval, ALLOW, hard], [hard, approval]):
        assert decide(rules) is Verdict.DENY


def test_a_hard_deny_can_be_scoped_to_a_mode() -> None:
    hard = rule("no-live", "HARD_DENY", modes=["live"])
    assert decide([ALLOW, hard], mode=RunMode.LIVE) is Verdict.DENY
    assert decide([ALLOW, hard], mode=RunMode.SHADOW, effect=EffectClass.READ) is Verdict.ALLOW


@pytest.mark.parametrize("bad", [
    rule("x", "ALLOW"),  # a permissive rule without explicit selectors
    rule("x", "SOMETHING"), {"effect": "ALLOW"},
    rule("x", "HARD_DENY", capabilities=[]), rule("x", "HARD_DENY", capabilities=["not-a-uuid"]),
    rule("x", "HARD_DENY", modes=["sometimes"]),
])
def test_a_rule_that_can_not_be_read_is_refused(bad: dict[str, object]) -> None:
    with pytest.raises((KeyError, ValueError)):
        policy_set_from_rows(TENANT, 1, [bad])


def test_duplicate_rule_ids_are_refused() -> None:
    with pytest.raises(ValueError):
        policy_set_from_rows(TENANT, 1, [ALLOW, ALLOW])
