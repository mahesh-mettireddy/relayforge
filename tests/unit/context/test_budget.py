"""Token estimation and budget allocation, CONTEXT_ENGINE sections 5 and 6 (TASK-25)."""

import pytest

from relayforge.application.context.budget import ContextBudgetError, Demand, allocate, default_allocation
from relayforge.application.context.tokens import STRATEGY_BYTES_DIV3, UnsupportedTokenizer, estimator_for


def test_estimator_is_a_documented_deterministic_upper_bound():
    est = estimator_for(STRATEGY_BYTES_DIV3)
    assert est("") == 0
    assert est("abc") == 1
    assert est("abcd") == 2  # rounds up
    assert est("é") == 1  # two UTF-8 bytes
    assert est("日本") == 2  # six bytes
    assert est("x" * 3000) == est("x" * 3000) == 1000


def test_unknown_tokenizer_strategy_is_rejected_not_guessed():
    with pytest.raises(UnsupportedTokenizer):
        estimator_for("approx")


def test_default_split_for_8k_matches_the_document():
    assert default_allocation(8192) == {
        "instructions": 1024, "task_state": 1024, "schemas": 1024, "evidence": 2048, "history": 1024, "output": 2048,
    }  # fmt: skip


def test_larger_window_gives_the_surplus_to_evidence():
    assert default_allocation(65_536)["evidence"] == 14_336 + (65_536 - 32_768)


def test_below_the_smallest_profile_is_refused():
    with pytest.raises(ContextBudgetError):
        default_allocation(2048)


def test_safety_margin_is_five_percent_and_working_limit_is_derived():
    a = allocate(8192, 4096, Demand(100, 100, 100, 100, 100))
    assert a.safety_margin == 409
    assert a.output_reserve == 2048
    assert a.working_input_limit == 8192 - 2048 - 409


def test_output_reserve_never_exceeds_the_profile_cap():
    assert allocate(8192, 500, Demand(1, 1, 1, 1, 1)).output_reserve == 500


def test_unused_tokens_flow_to_evidence_then_history():
    a = allocate(8192, 4096, Demand(10, 10, 10, 9000, 5000))
    working = a.working_input_limit
    assert a.granted["evidence"] == working - 30  # all the room that is left
    assert a.granted["history"] == 0  # history shrinks first


def test_history_keeps_what_evidence_leaves():
    a = allocate(8192, 4096, Demand(10, 10, 10, 100, 100))
    assert (a.granted["evidence"], a.granted["history"]) == (100, 100)


def test_mandatory_content_that_does_not_fit_raises_and_lists_items():
    with pytest.raises(ContextBudgetError) as e:
        allocate(8192, 4096, Demand(3000, 3000, 10, 0, 0), (("entity:a", 2900), ("task_state", 3000)))
    assert e.value.err_code == "CONTEXT_BUDGET_EXCEEDED"
    assert e.value.items == (("entity:a", 2900), ("task_state", 3000))


def test_schemas_are_not_truncated_either():
    with pytest.raises(ContextBudgetError):
        allocate(4096, 768, Demand(700, 700, 3000, 0, 0))
