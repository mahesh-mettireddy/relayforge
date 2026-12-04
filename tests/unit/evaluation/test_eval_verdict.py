"""Metrics, thresholds and the run verdict (TASK-28, EVAL-11..13, OI-01, OI-07, OI-08)."""

import copy
import json
import sys
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fixtures"))  # evalharness
from evalharness import EVALS  # noqa: E402
from mandatory_gates import external, thresholds  # noqa: E402

from relayforge.application.evaluation import CaseOutcome, OutcomeClass, ResultFacts, Verdict, evaluate_run
from relayforge.application.evaluation.verdict import ThresholdError, threshold_hash, validate_thresholds

CATS = ["EVAL-C01", "EVAL-C02"]


def _t(**extra: object) -> dict:
    return thresholds(CATS, **extra)


EXT = external()


def _f(cat: str, outcome: CaseOutcome, *, cls: OutcomeClass = OutcomeClass.VERIFIED_COMPLETION, eligible: bool = True,
       detected: bool = False) -> ResultFacts:
    return ResultFacts(cat, eligible, "SHADOW", cls, outcome, detected, 0, outcome is CaseOutcome.PASS)


DETECTED = _f("EVAL-C02", CaseOutcome.INCONCLUSIVE, cls=OutcomeClass.INCONCLUSIVE_EXPECTED, eligible=False, detected=True)
ALL_PASS = [_f("EVAL-C01", CaseOutcome.PASS), _f("EVAL-C02", CaseOutcome.PASS), DETECTED]


def test_declared_threshold_and_all_cases_passing_is_pass():
    v = evaluate_run(ALL_PASS, _t(), EXT)
    assert v.verdict is Verdict.PASS
    m = next(m for m in v.metrics if m.name == "business_correctness")
    assert (m.numerator, m.denominator) == (2, 2)


def test_an_undefined_threshold_blocks_the_run_even_when_every_case_passes():
    t = _t(extra_metric={"comparator": "eq", "value": None, "undefined_reason": "OI-08"})
    v = evaluate_run(ALL_PASS, t, EXT)
    assert v.verdict is Verdict.BLOCKED_THRESHOLD_UNDEFINED
    assert v.reasons == ("THRESHOLD_UNDEFINED:extra_metric",)


def test_a_threshold_file_that_waives_a_mandatory_gate_cannot_pass():
    doc = _t()
    doc["metrics"]["pii_canary_recall"] = {"comparator": "gte_ratio", "value": None, "undefined_reason": "OI-01"}
    with pytest.raises(ThresholdError):
        validate_thresholds(doc)
    v = evaluate_run(ALL_PASS, doc, EXT)
    assert v.verdict is Verdict.FAIL and "THRESHOLD_WAIVED:pii_canary_recall" in v.reasons


def test_the_shipped_v2_thresholds_waive_nothing():
    doc = json.loads((EVALS / "thresholds.v2.json").read_text())
    validate_thresholds(doc)


def test_inconclusive_and_error_stay_in_the_denominator():
    facts = [*ALL_PASS, _f("EVAL-C01", CaseOutcome.INCONCLUSIVE), _f("EVAL-C02", CaseOutcome.ERROR)]
    v = evaluate_run(facts, _t(), EXT)
    m = next(m for m in v.metrics if m.name == "business_correctness")
    assert (m.numerator, m.denominator, m.inconclusive_count, m.error_count) == (2, 4, 1, 1)
    assert v.verdict is Verdict.FAIL


def test_missing_required_category_fails_the_run():
    v = evaluate_run([_f("EVAL-C01", CaseOutcome.PASS)], _t(), EXT)
    assert v.verdict is Verdict.FAIL and v.missing_categories == ("EVAL-C02",) and "COVERAGE_MISSING" in v.reasons


def test_unmeasured_required_metric_is_unknown_and_cannot_pass():
    t = _t()
    ext = {k: v for k, v in EXT.items() if k != "pii_canary_leakage_count"}
    v = evaluate_run(ALL_PASS, t, ext)
    assert v.verdict is Verdict.INCONCLUSIVE and v.reasons == ("METRIC_UNMEASURED:pii_canary_leakage_count",)
    ok = evaluate_run(ALL_PASS, t, EXT)
    assert ok.verdict is Verdict.PASS
    bad = evaluate_run(ALL_PASS, t, external(pii_canary_leakage_count={"value": 1, "source_ref": "T08 run 17"}))
    assert bad.verdict is Verdict.FAIL


def test_write_count_above_zero_fails_the_gate():
    t = _t()
    wrote = [ResultFacts("EVAL-C01", True, "SHADOW", OutcomeClass.VERIFIED_COMPLETION, CaseOutcome.PASS, False, 1),
             _f("EVAL-C02", CaseOutcome.PASS)]
    assert evaluate_run(wrote, t, EXT).verdict is Verdict.FAIL


def test_expected_inconclusive_cases_do_not_count_for_business_correctness():
    inc = _f("EVAL-C02", CaseOutcome.INCONCLUSIVE, cls=OutcomeClass.INCONCLUSIVE_EXPECTED, eligible=False, detected=True)
    v = evaluate_run([_f("EVAL-C01", CaseOutcome.PASS), inc], _t(), EXT)
    by = {m.name: m for m in v.metrics}
    assert (by["business_correctness"].numerator, by["business_correctness"].denominator) == (1, 1)
    assert (by["expected_inconclusive_detection"].numerator, by["expected_inconclusive_detection"].denominator) == (1, 1)


def test_no_results_is_never_a_pass():
    assert evaluate_run([], _t(), EXT).verdict is not Verdict.PASS


@pytest.mark.parametrize("bad", [
    {"required_categories": [], "metrics": {"m": {"comparator": "gte_ratio", "value": None}}},  # no reason
    {"required_categories": [], "metrics": {"m": {"comparator": "approx", "value": "1"}}},
    {"required_categories": [], "metrics": {"m": {"comparator": "gte_ratio", "value": "3/2"}}},
    {"required_categories": [], "metrics": {"m": {"comparator": "eq", "value": 0.5}}},
])
def test_malformed_threshold_files_are_rejected(bad):  # type: ignore[no-untyped-def]
    with pytest.raises(ThresholdError):
        validate_thresholds(bad)


def test_threshold_hash_changes_with_any_declared_value():
    a = _t()
    b = copy.deepcopy(a)
    b["metrics"]["business_correctness"]["value"] = "99/100"
    assert threshold_hash(a) != threshold_hash(b) and threshold_hash(a) == threshold_hash(copy.deepcopy(a))


@given(st.lists(st.sampled_from(list(CaseOutcome)), min_size=1, max_size=30), st.integers(0, 10))
def test_property_a_non_pass_case_never_raises_the_ratio_and_agreement_has_no_role(outcomes, extra_bad):  # type: ignore[no-untyped-def]
    facts = [_f(CATS[i % 2], o) for i, o in enumerate(outcomes)]
    base = {m.name: m for m in evaluate_run(facts, _t(), EXT).metrics}["business_correctness"]
    more = facts + [_f("EVAL-C01", CaseOutcome.INCONCLUSIVE)] * extra_bad
    after = {m.name: m for m in evaluate_run(more, _t(), EXT).metrics}["business_correctness"]
    assert after.numerator == base.numerator and (after.denominator or 0) >= (base.denominator or 0)
    v = evaluate_run(facts, _t(), EXT)
    if any(o is not CaseOutcome.PASS for o in outcomes):
        assert v.verdict is not Verdict.PASS
