"""The deterministic plan of a contract (ADR-29): strict parsing, run inputs and the stored policy vocabulary."""

from copy import deepcopy
from uuid import uuid4

import pytest

from relayforge.application.shadow.plan import (
    PlanInvalid,
    build_spec,
    exact_field_rules,
    is_deterministic,
    mixed_mode_reason,
    parse_plan,
    run_inputs,
    unapproved_exact_fields,
)
from relayforge.domain.ids import CapabilityId, TenantId
from relayforge.domain.policy import PolicyEffect
from relayforge.infrastructure.shadow.policy import policy_from_rules

GRAPH = {
    "execution_mode": "deterministic",
    "deterministic": {
        "capabilities": {"file": "files.read", "query": "ledger.read", "match": "compute.match_records"},
        "query": "ledger_snapshot",
        "baseline_format": {"category_map": {"amount_mismatch": "amount_mismatch"}},
        "digest_fields": ["trade_ref", "amount", "currency"],
        "exact_fields": ["trade_ref", "amount", "currency"],
    },
}
INPUTS = {"inputs": {"baseline_file": "b.json", "left_file": "l.csv", "right_snapshot_file": "r.csv"}}


def test_only_an_explicit_mode_leaves_the_planner_path() -> None:
    assert not is_deterministic({}) and not is_deterministic(None) and not is_deterministic({"steps": []})
    assert is_deterministic(GRAPH)
    assert is_deterministic({"execution_mode": "dynamic"})  # any other value is not silently a planner contract
    with pytest.raises(PlanInvalid):
        parse_plan({"execution_mode": "dynamic"})


def test_a_valid_block_is_parsed_with_exact_decimal_defaults() -> None:
    plan = parse_plan(GRAPH)
    assert plan.tolerance == "0" and plan.max_rows == 1000 and plan.explain is False
    assert plan.capability_keys == {"file": "files.read", "query": "ledger.read", "match": "compute.match_records"}
    assert plan.exact_fields == ("trade_ref", "amount", "currency")


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.pop("capabilities"),
        lambda d: d["capabilities"].pop("match"),
        lambda d: d.update(unknown=1),
        lambda d: d.update(tolerance="-1"),
        lambda d: d.update(tolerance=0.5),
        lambda d: d.update(max_rows=0),
        lambda d: d.update(max_rows=True),
        lambda d: d.update(explain="yes"),
        lambda d: d.update(digest_fields=["trade_ref"]),
        lambda d: d.update(exact_fields=["a", "a"]),
        lambda d: d.update(query="bad name"),
        lambda d: d["baseline_format"].update(category_map={}),
        lambda d: d["baseline_format"].update(surprise="x"),
    ],
)
def test_a_malformed_block_fails_closed_with_a_typed_code(change) -> None:  # type: ignore[no-untyped-def]
    graph = deepcopy(GRAPH)
    change(graph["deterministic"])
    with pytest.raises(PlanInvalid) as err:
        parse_plan(graph)
    assert err.value.code == "DETERMINISTIC_PLAN_INVALID"


def test_run_inputs_are_strings_and_small_integers_only() -> None:
    files, params = run_inputs({"inputs": {**INPUTS["inputs"], "query_params": {"day": "2026-12-01", "n": 3}}})
    assert files["left_file"] == "l.csv" and params == {"day": "2026-12-01", "n": 3}
    for bad in (
        {}, {"inputs": {}}, {"inputs": {**INPUTS["inputs"], "left_file": 5}},
        {"inputs": {**INPUTS["inputs"], "query_params": {"x": True}}},
        {"inputs": {**INPUTS["inputs"], "query_params": {"x": 1.5}}},
        {"inputs": {**INPUTS["inputs"], "query_params": {"bad key": "x"}}},
    ):  # fmt: skip
        with pytest.raises(PlanInvalid) as err:
            run_inputs(bad)
        assert err.value.code == "RUN_INPUTS_INVALID"


def test_the_spec_binds_stored_capability_identities() -> None:
    plan = parse_plan(GRAPH)
    ids = {role: (CapabilityId(uuid4()), 1) for role in ("file", "query", "match")}
    spec = build_spec(plan, ids, INPUTS)
    assert spec.file_cap.capability_id == ids["file"][0] and spec.match_cap.capability_id == ids["match"][0]
    assert spec.baseline_file == "b.json" and spec.tolerance == "0"
    with pytest.raises(PlanInvalid):
        build_spec(plan, {"file": ids["file"]}, INPUTS)


def test_api_data_classes_are_compared_in_the_vocabulary_of_the_evaluator() -> None:
    cap = str(uuid4())
    rule = {"rule_id": "r", "effect": "ALLOW", "capabilities": [cap], "destinations": ["d"],
            "data_classes": ["INTERNAL"], "modes": ["shadow"], "effects": ["READ"]}  # fmt: skip
    policy = policy_from_rules(TenantId(uuid4()), 1, [rule])
    assert policy.rules[0].data_classes == frozenset({"internal"}) and policy.rules[0].effect is PolicyEffect.ALLOW
    with pytest.raises(ValueError):
        policy_from_rules(TenantId(uuid4()), 1, [{**rule, "surprise": 1}])


@pytest.mark.parametrize("name", ["rows", "Entries", "memo", "NAME", "email", "counts"])
def test_b2_01_container_and_free_text_names_cannot_be_declared_exact(name: str) -> None:
    graph = deepcopy(GRAPH)
    graph["deterministic"]["exact_fields"] = ["amount", name]
    with pytest.raises(PlanInvalid) as err:
        parse_plan(graph)
    assert err.value.code == "DETERMINISTIC_PLAN_INVALID" and name in str(err.value)


def test_b2_04_exact_fields_need_an_allow_rule_of_the_privacy_version() -> None:
    names = ["amount", "trade_ref"]
    rules = exact_field_rules(["amount"], "INTERNAL")
    assert unapproved_exact_fields(names, rules) == ["trade_ref"]
    assert unapproved_exact_fields(names, exact_field_rules(names, "INTERNAL")) == []
    assert unapproved_exact_fields(names, [{**rules[0], "handling": "MASK"}]) == names
    assert unapproved_exact_fields(names, {}) == names


def test_b1_01_a_deterministic_contract_cannot_carry_planner_steps_or_approval_requirements() -> None:
    mixed = deepcopy(GRAPH)
    mixed["steps"] = [{"step_key": "send", "capability_ids": []}]
    with pytest.raises(PlanInvalid, match="MIXED_MODE"):
        parse_plan(mixed)
    with_context = {**deepcopy(GRAPH), "context": {"max_items": 3}}
    with pytest.raises(PlanInvalid, match="MIXED_MODE"):
        parse_plan(with_context)
    assert mixed_mode_reason(GRAPH, {}) is None and mixed_mode_reason(GRAPH, None) is None
    assert mixed_mode_reason(GRAPH, {"minimum_risk_class": "HIGH"}) is not None
