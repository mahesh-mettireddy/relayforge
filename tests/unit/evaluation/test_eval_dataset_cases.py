"""Every case of the committed dataset runs through the real shadow path and is graded (TASK-28, T03, T23).

The baseline is the real example script. The expected outcomes in `evals/` were authored from the business rules,
so these tests are checks of the implementation against an independent oracle, not snapshots of its output.
"""

import asyncio
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fixtures"))  # evalharness

from evalharness import EVALS, bundle, runner  # noqa: E402

from relayforge.application.evaluation import CaseOutcome, DatasetError, Observation, grade_case
from relayforge.application.evaluation.dataset import build_bundle
from relayforge.application.evaluation.model import EXECUTOR_EXTERNAL, EXECUTOR_SHADOW, SPLIT_HOLDOUT
from relayforge.infrastructure.evaluation import load_dataset_dir

B = bundle()
SHADOW = [c for c in B.cases if c.executor == EXECUTOR_SHADOW]


def _observe(case) -> Observation:  # type: ignore[no-untyped-def]
    return asyncio.run(runner().run(case))


@pytest.mark.parametrize("case", SHADOW, ids=lambda c: c.case_key)
def test_each_case_has_the_outcome_the_business_rules_give(case):  # type: ignore[no-untyped-def]
    grade = grade_case(case, _observe(case))
    if case.expected_class.value == "INCONCLUSIVE_EXPECTED":
        # EVAL-10: detected correctly, and still INCONCLUSIVE, never PASS.
        assert grade.outcome is CaseOutcome.INCONCLUSIVE and grade.expected_inconclusive_detected
    else:
        assert grade.outcome is CaseOutcome.PASS, [a for a in grade.assertions if not a.passed]
    assert grade.write_calls == 0


def test_catalogue_is_present_in_dev_and_holdout_and_external_cases_are_never_graded():
    for split in ("TRAIN_DEV", "HOLDOUT"):
        assert {c.category for c in B.cases if c.split == split} == {f"EVAL-C{i:02d}" for i in range(1, 13)}
    external = [c for c in B.cases if c.executor == EXECUTOR_EXTERNAL]
    assert {c.category for c in external} == {"EVAL-C07", "EVAL-C08", "EVAL-C09", "EVAL-C12"}
    assert not any(c.eligible for c in external)


def test_the_full_example_files_have_the_independent_expected_counts():
    case = next(c for c in B.cases if c.case_key == "EVAL-C01-dev-full")
    assert case.expected is not None
    assert (case.expected["unmatched_count"], case.expected["matched_count"]) == (20, 180)
    grade = grade_case(case, _observe(case))
    assert grade.outcome is CaseOutcome.PASS
    # The legacy baseline does not check currency, so it is wrong against the independent outcome.
    assert grade.baseline_correct is False


def test_baseline_that_agrees_with_the_candidate_but_not_with_the_expected_outcome_fails():
    """Legacy agreement alone never yields PASS (principle 2)."""
    case = next(c for c in B.cases if c.case_key == "EVAL-C02-dev-02")
    obs = _observe(case)
    assert grade_case(case, obs).legacy_agreement is True  # baseline and candidate agree on this case
    wrong = type(case)(**{**case.__dict__, "expected": {**case.expected, "unmatched": [], "unmatched_count": 0,
                                                        "missing_records": {"in_ledger": [], "in_settlement": []},
                                                        "matched_count": 2}})
    grade = grade_case(wrong, obs)
    assert grade.legacy_agreement is True and grade.outcome is CaseOutcome.FAIL


def test_agreement_without_an_independent_expected_outcome_is_error_not_pass():
    case = next(c for c in B.cases if c.case_key == "EVAL-C01-dev-01")
    obs = _observe(case)
    bare = type(case)(**{**case.__dict__, "expected": None})
    grade = grade_case(bare, obs)
    assert grade.legacy_agreement is True and grade.outcome is CaseOutcome.ERROR
    assert grade.reason_code == "NO_INDEPENDENT_EXPECTED"


def test_a_self_contradicting_oracle_is_error():
    case = next(c for c in B.cases if c.case_key == "EVAL-C02-dev-01")
    bad = type(case)(**{**case.__dict__, "expected": {**case.expected, "unmatched_count": 5}})
    assert grade_case(bad, _observe(case)).outcome is CaseOutcome.ERROR


@pytest.mark.parametrize("field,value", [("total_difference", "0.02"), ("matched_count", 99)])
def test_boundary_and_known_bad_expectations_fail(field, value):  # type: ignore[no-untyped-def]
    case = next(c for c in B.cases if c.case_key == "EVAL-C01-dev-02")
    bad_expected = {**case.expected, field: value}
    if field == "total_difference":  # keep the oracle self-consistent so the failure comes from the comparison
        bad_expected["unmatched"] = [{**case.expected["unmatched"][0], "difference": "0.02"}]
    bad = type(case)(**{**case.__dict__, "expected": bad_expected})
    assert grade_case(bad, _observe(case)).outcome is CaseOutcome.FAIL


def test_a_candidate_result_over_a_changed_input_cannot_pass_an_inconclusive_expectation():
    case = next(c for c in B.cases if c.case_key == "EVAL-C06-dev-01")
    pretend = type(case)(**{**case.__dict__, "snapshot": {**case.snapshot, "live_ledger_csv": case.snapshot["ledger_csv"]}})
    grade = grade_case(case, _observe(pretend))  # the input did not change, so a result exists
    assert grade.outcome is CaseOutcome.FAIL and grade.reason_code == "RESULT_OVER_INVALID_INPUT"


def test_holdout_results_carry_no_assertion_detail():
    case = next(c for c in B.cases if c.case_key == "EVAL-C01-holdout-02")
    grade = grade_case(case, _observe(case))
    doc = grade.metrics_doc(case)
    assert case.split == SPLIT_HOLDOUT and all(set(a) == {"name", "passed"} for a in doc["assertions"])
    text = str(doc)
    assert "600.50" not in text and "-0.50" not in text  # no expected value of the holdout oracle


def test_runner_has_no_write_path_and_counts_unknown_capabilities():
    counts = Counter(grade_case(c, _observe(c)).write_calls for c in SHADOW)
    assert counts == {0: len(SHADOW)}


def test_dataset_rules_are_enforced():
    manifest = {"dataset_id": "x", "dataset_version": 1, "designation": "REAL", "provenance": {}, "data_handling": "x"}
    with pytest.raises(DatasetError):
        build_bundle(manifest, {"metrics": {}, "required_categories": []}, [])
    assert load_dataset_dir(EVALS).content_hash == B.content_hash  # deterministic
    changed = [c if c.case_key != "EVAL-C02-dev-02" else type(c)(**{**c.__dict__, "tolerance": "1"}) for c in B.cases]
    other = type(B)(**{**B.__dict__, "cases": tuple(changed)})
    assert other.content_hash != B.content_hash  # EVAL-03: any change is a new version
