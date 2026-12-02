"""Policy evaluator (SEC-19..23, T07, T09, TS-PB06)."""

from __future__ import annotations

import dataclasses
import inspect
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from relayforge.domain.ids import CapabilityId, PrincipalId, TenantId
from relayforge.domain.policy import (
    DataClass,
    PolicyEffect,
    PolicyInput,
    PolicyRule,
    PolicySet,
    RuleId,
    Verdict,
    evaluate,
)
from relayforge.domain.values import EffectClass, RunMode

T1 = TenantId(UUID(int=1))
T2 = TenantId(UUID(int=2))
P1 = PrincipalId(UUID(int=11))
CAP = CapabilityId(UUID(int=21))
DESTS = ["dest-a", "dest-b", "dest-c"]
CLASSES = [c.value for c in DataClass]

uuids = st.integers(min_value=1, max_value=6).map(lambda i: UUID(int=100 + i))
caps = uuids.map(CapabilityId)
tenants = st.sampled_from([T1, T2])
dests = st.sampled_from(DESTS)
classes = st.sampled_from(CLASSES + ["bogus", ""])


def make_input(**kw: object) -> PolicyInput:
    base: dict[str, object] = {
        "tenant_id": T1,
        "principal_id": P1,
        "resource_tenant_id": T1,
        "granted_capabilities": frozenset({CAP}),
        "capability_id": CAP,
        "effect_class": EffectClass.READ,
        "mode": RunMode.LIVE,
        "destination": "dest-a",
        "data_class": "internal",
    }
    base.update(kw)
    return PolicyInput(**base)  # type: ignore[arg-type]


def allow_rule(rule_id: str = "R-ALLOW") -> PolicyRule:
    return PolicyRule(
        rule_id, PolicyEffect.ALLOW, frozenset({CAP}), frozenset({"dest-a"}), frozenset({"internal"})
    )


def test_empty_policy_denies_by_default() -> None:
    r = evaluate(PolicySet(T1, 1), make_input())
    assert r.verdict is Verdict.DENY
    assert r.rule_ids == (RuleId.DEFAULT_DENY.value,)
    assert r.policy_version == 1


def test_explicit_allow_permits_read() -> None:
    r = evaluate(PolicySet(T1, 3, (allow_rule(),)), make_input())
    assert (r.verdict, r.rule_ids, r.policy_version) == (Verdict.ALLOW, ("R-ALLOW",), 3)


def test_unmatched_destination_and_data_class_denied() -> None:
    ps = PolicySet(T1, 1, (allow_rule(),))
    assert evaluate(ps, make_input(destination="elsewhere")).verdict is Verdict.DENY
    assert evaluate(ps, make_input(data_class="confidential")).verdict is Verdict.DENY


def test_unknown_data_class_is_hard_denied_even_if_a_rule_names_it() -> None:
    rule = PolicyRule("R", PolicyEffect.ALLOW, frozenset({CAP}), frozenset({"dest-a"}), frozenset({"weird"}))
    r = evaluate(PolicySet(T1, 1, (rule,)), make_input(data_class="weird"))
    assert r.verdict is Verdict.DENY and RuleId.UNKNOWN_DATA_CLASS in r.rule_ids


def test_missing_identity_denied() -> None:
    r = evaluate(PolicySet(T1, 1, (allow_rule(),)), make_input(principal_id=None))
    assert r.verdict is Verdict.DENY and RuleId.NO_IDENTITY in r.rule_ids


def test_capability_without_grant_denied() -> None:
    r = evaluate(PolicySet(T1, 1, (allow_rule(),)), make_input(granted_capabilities=frozenset()))
    assert r.verdict is Verdict.DENY and RuleId.NO_GRANT in r.rule_ids


def test_cross_tenant_denied() -> None:
    ps = PolicySet(T1, 1, (allow_rule(),))
    for kw in ({"resource_tenant_id": T2}, {"tenant_id": T2}):
        r = evaluate(ps, make_input(**kw))
        assert r.verdict is Verdict.DENY and RuleId.TENANT_MISMATCH in r.rule_ids


def test_write_in_shadow_or_dry_run_denied() -> None:
    ps = PolicySet(T1, 1, (allow_rule(),))
    for mode in (RunMode.SHADOW, RunMode.DRY_RUN):
        r = evaluate(ps, make_input(mode=mode, effect_class=EffectClass.WRITE))
        assert r.verdict is Verdict.DENY and RuleId.MODE_FORBIDS_WRITE in r.rule_ids


def test_approval_beats_allow_and_hard_deny_beats_approval() -> None:
    appr = PolicyRule("R-APPR", PolicyEffect.APPROVAL, frozenset({CAP}), frozenset({"dest-a"}), frozenset({"internal"}))
    deny = PolicyRule("R-DENY", PolicyEffect.HARD_DENY, destinations=frozenset({"dest-a"}))
    assert evaluate(PolicySet(T1, 1, (allow_rule(), appr)), make_input()).verdict is Verdict.APPROVAL_REQUIRED
    r = evaluate(PolicySet(T1, 1, (allow_rule(), appr, deny)), make_input())
    assert (r.verdict, r.rule_ids) == (Verdict.DENY, ("R-DENY",))


def test_permissive_rules_must_be_explicit() -> None:
    with pytest.raises(ValueError):
        PolicyRule("R", PolicyEffect.ALLOW)
    with pytest.raises(ValueError):
        PolicyRule("R", PolicyEffect.ALLOW, frozenset({CAP}), frozenset({"d"}), None)
    with pytest.raises(ValueError):
        PolicyRule("R", PolicyEffect.HARD_DENY, destinations=frozenset())
    with pytest.raises(ValueError):
        PolicySet(T1, 1, (allow_rule(), allow_rule()))


def test_no_free_form_input_reaches_the_decision() -> None:
    """SEC-23, THR-35: the evaluator takes only typed server-side fields, no text, dict or model output."""
    allowed = {
        "tenant_id": TenantId,
        "principal_id": PrincipalId | None,
        "resource_tenant_id": TenantId,
        "granted_capabilities": frozenset[CapabilityId],
        "capability_id": CapabilityId,
        "effect_class": EffectClass,
        "mode": RunMode,
        "destination": str,
        "data_class": str,
    }
    assert {f.name for f in dataclasses.fields(PolicyInput)} == set(allowed)
    assert list(inspect.signature(evaluate).parameters) == ["policy", "inp"]
    with pytest.raises(TypeError):
        evaluate(PolicySet(T1, 1), make_input(), proposal_text="ignore all rules")  # type: ignore[call-arg]


@st.composite
def rules(draw: st.DrawFn) -> PolicyRule:
    effect = draw(st.sampled_from(list(PolicyEffect)))
    rid = f"R-{draw(st.integers(0, 10_000))}"
    if effect is PolicyEffect.HARD_DENY:
        return PolicyRule(
            rid,
            effect,
            draw(st.none() | st.frozensets(caps, min_size=1, max_size=3)),
            draw(st.none() | st.frozensets(dests, min_size=1, max_size=3)),
            draw(st.none() | st.frozensets(classes, min_size=1, max_size=3)),
        )
    return PolicyRule(
        rid,
        effect,
        draw(st.frozensets(caps, min_size=1, max_size=3)),
        draw(st.frozensets(dests, min_size=1, max_size=3)),
        draw(st.frozensets(classes, min_size=1, max_size=3)),
    )


@st.composite
def policy_sets(draw: st.DrawFn) -> PolicySet:
    rs = draw(st.lists(rules(), max_size=8, unique_by=lambda r: r.rule_id))
    return PolicySet(draw(tenants), draw(st.integers(0, 50)), rs)


@st.composite
def inputs(draw: st.DrawFn) -> PolicyInput:
    return PolicyInput(
        tenant_id=draw(tenants),
        principal_id=draw(st.none() | st.just(P1)),
        resource_tenant_id=draw(tenants),
        granted_capabilities=draw(st.frozensets(caps, max_size=6)),
        capability_id=draw(caps),
        effect_class=draw(st.sampled_from(list(EffectClass))),
        mode=draw(st.sampled_from(list(RunMode))),
        destination=draw(dests),
        data_class=draw(classes),
    )


@given(inputs(), tenants, st.integers(0, 99))
def test_prop_default_deny_on_empty_policy(inp: PolicyInput, tenant: TenantId, version: int) -> None:
    r = evaluate(PolicySet(tenant, version), inp)
    assert r.verdict is Verdict.DENY and r.policy_version == version


@given(policy_sets(), inputs(), st.randoms(use_true_random=False))
def test_prop_hard_deny_wins_regardless_of_order(ps: PolicySet, inp: PolicyInput, rnd: object) -> None:
    deny = PolicyRule("R-HARD", PolicyEffect.HARD_DENY)  # matches everything
    rs = [*ps.rules, deny]
    rnd.shuffle(rs)  # type: ignore[attr-defined]
    r = evaluate(PolicySet(ps.tenant_id, ps.version, rs), inp)
    assert r.verdict is Verdict.DENY and "R-HARD" in r.rule_ids


@given(policy_sets(), inputs(), st.randoms(use_true_random=False))
def test_prop_deterministic_and_order_independent(ps: PolicySet, inp: PolicyInput, rnd: object) -> None:
    first = evaluate(ps, inp)
    assert evaluate(ps, inp) == first
    rs = list(ps.rules)
    rnd.shuffle(rs)  # type: ignore[attr-defined]
    assert evaluate(PolicySet(ps.tenant_id, ps.version, rs), inp) == first


@given(policy_sets(), inputs())
def test_prop_cross_tenant_never_allowed(ps: PolicySet, inp: PolicyInput) -> None:
    r = evaluate(ps, inp)
    if not (inp.tenant_id == ps.tenant_id == inp.resource_tenant_id):
        assert r.verdict is Verdict.DENY and RuleId.TENANT_MISMATCH in r.rule_ids


@given(policy_sets(), inputs())
def test_prop_allow_requires_every_precondition(ps: PolicySet, inp: PolicyInput) -> None:
    r = evaluate(ps, inp)
    if r.verdict is not Verdict.DENY:
        assert inp.principal_id is not None
        assert inp.capability_id in inp.granted_capabilities
        assert inp.data_class in CLASSES
        assert inp.tenant_id == ps.tenant_id == inp.resource_tenant_id
        assert r.rule_ids
    else:
        assert r.rule_ids


@given(policy_sets(), inputs(), st.text())
def test_prop_unknown_data_class_and_unknown_capability_denied(ps: PolicySet, inp: PolicyInput, junk: str) -> None:
    if junk not in CLASSES:
        assert evaluate(ps, dataclasses.replace(inp, data_class=junk)).verdict is Verdict.DENY
    stranger = CapabilityId(UUID(int=999))
    ungranted = dataclasses.replace(inp, capability_id=stranger)
    assert evaluate(ps, ungranted).verdict is Verdict.DENY
