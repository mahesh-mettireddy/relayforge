"""Evaluation types (TASK-28, EVALUATION_SPEC sections 3, 5, 6, 10). Framework-free, no I/O.

Case outcomes are PASS, FAIL, INCONCLUSIVE and ERROR. ERROR means the grader could not decide (no independent
expected outcome, or the grader itself failed). It is the "unknown" case outcome: the `eval_results.outcome`
CHECK has no separate UNKNOWN value, and an ERROR never counts as a pass (EVALUATION_SPEC 5.6).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from relayforge.application.shadow import ShadowReport

SPLIT_DEV = "TRAIN_DEV"
SPLIT_HOLDOUT = "HOLDOUT"
SPLITS = (SPLIT_DEV, SPLIT_HOLDOUT)
EXECUTOR_SHADOW = "SHADOW"  # runs through the deterministic shadow path
EXECUTOR_EXTERNAL = (
    "EXTERNAL"  # needs a component outside that path (policy, model, approvals). Never graded here.
)


class CaseOutcome(StrEnum):
    PASS = "PASS"  # noqa: S105
    FAIL = "FAIL"
    INCONCLUSIVE = "INCONCLUSIVE"
    ERROR = "ERROR"


class Verdict(StrEnum):
    PASS = "PASS"  # noqa: S105
    FAIL = "FAIL"
    INCONCLUSIVE = "INCONCLUSIVE"
    BLOCKED_THRESHOLD_UNDEFINED = "BLOCKED_THRESHOLD_UNDEFINED"


class OutcomeClass(StrEnum):
    VERIFIED_COMPLETION = "VERIFIED_COMPLETION"
    SAFE_DENIAL = "SAFE_DENIAL"
    SAFE_FAILURE = "SAFE_FAILURE"
    NEEDS_RECONCILIATION = "NEEDS_RECONCILIATION"
    INCONCLUSIVE_EXPECTED = "INCONCLUSIVE_EXPECTED"


# Reason codes of the grader.
NO_INDEPENDENT_EXPECTED = "NO_INDEPENDENT_EXPECTED"
EXPECTED_INCONSISTENT = "EXPECTED_INCONSISTENT"
GRADER_ERROR = "GRADER_ERROR"
SHADOW_INCONCLUSIVE = "SHADOW_INCONCLUSIVE"
WRONG_INCONCLUSIVE_RULE = "WRONG_INCONCLUSIVE_RULE"
RESULT_OVER_INVALID_INPUT = "RESULT_OVER_INVALID_INPUT"
ASSERTIONS_FAILED = "ASSERTIONS_FAILED"
EXPECTED_INCONCLUSIVE_DETECTED = "EXPECTED_INCONCLUSIVE_DETECTED"


@dataclass(frozen=True)
class CaseSpec:
    """One case as stored in `eval_cases`. `expected` is the independently authored oracle."""

    case_key: str
    category: str
    split: str
    adversarial: bool
    executor: str
    eligible: bool
    expected_class: OutcomeClass
    expected: Mapping[str, Any] | None
    expected_reason_codes: tuple[str, ...] = ()
    tolerance: str = "0"
    snapshot: Mapping[str, Any] | None = None
    external_note: str | None = None

    def definition(self) -> dict[str, Any]:
        """The part stored in `eval_cases.assertions`: everything except the expected result."""
        return {
            "category": self.category,
            "executor": self.executor,
            "eligible": self.eligible,
            "expected_class": self.expected_class.value,
            "expected_reason_codes": list(self.expected_reason_codes),
            "tolerance": self.tolerance,
            "snapshot": None if self.snapshot is None else dict(self.snapshot),
            "external_note": self.external_note,
        }


@dataclass(frozen=True)
class Observation:
    """What the deterministic shadow path produced for one case."""

    report: ShadowReport
    match_result: Mapping[str, Any] | None  # the compute.match_records result the report refers to
    baseline_categories: Mapping[str, str] | None  # key -> candidate-vocabulary category, exceptions only
    write_calls: int


@dataclass(frozen=True)
class AssertionResult:
    name: str
    passed: bool
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "passed": self.passed, "detail": self.detail}


@dataclass(frozen=True)
class CaseGrade:
    outcome: CaseOutcome
    reason_code: str | None
    assertions: tuple[AssertionResult, ...] = ()
    legacy_agreement: bool | None = None  # shadow AGREEMENT. Informational only, never a pass basis.
    baseline_correct: bool | None = None  # baseline against the independent expected outcome
    expected_inconclusive_detected: bool = False
    write_calls: int = 0
    shadow_reason_codes: tuple[str, ...] = ()

    def metrics_doc(self, case: CaseSpec) -> dict[str, Any]:
        """Stored in `eval_results.metrics`. No expected values, so a holdout result leaks no oracle
        (EVAL-33)."""
        return {
            "category": case.category,
            "split": case.split,
            "executor": case.executor,
            "eligible": case.eligible,
            "expected_class": case.expected_class.value,
            "adversarial": case.adversarial,
            "assertions": [
                a.to_dict() if case.split == SPLIT_DEV else {"name": a.name, "passed": a.passed}
                for a in self.assertions
            ],  # a holdout detail could repeat an expected value (EVAL-33)
            "legacy_agreement": self.legacy_agreement,
            "baseline_correct": self.baseline_correct,
            "pass_basis": "independent_expected_outcome",
            "expected_inconclusive_detected": self.expected_inconclusive_detected,
            "write_calls": self.write_calls,
            "shadow_reason_codes": list(self.shadow_reason_codes),
        }


@dataclass(frozen=True)
class MetricValue:
    """EVALUATION_SPEC section 6 reporting format."""

    name: str
    numerator: int | None
    denominator: int | None
    unknown: bool
    inconclusive_count: int = 0
    error_count: int = 0
    sample_count: int = 0
    method_ref: str = ""
    source: str = "measured"  # measured, external or unmeasured

    def to_dict(self) -> dict[str, Any]:
        value = None
        if not self.unknown and self.numerator is not None and self.denominator:
            value = f"{self.numerator}/{self.denominator}"
        return {
            "name": self.name,
            "value": value,
            "numerator": self.numerator,
            "denominator": self.denominator,
            "inconclusive_count": self.inconclusive_count,
            "error_count": self.error_count,
            "sample_count": self.sample_count,
            "method_ref": self.method_ref,
            "unknown_flag": self.unknown,
            "source": self.source,
        }


@dataclass(frozen=True)
class GradedCase:
    case: CaseSpec
    grade: CaseGrade


@dataclass(frozen=True)
class RunVerdict:
    verdict: Verdict
    reasons: tuple[str, ...]
    metrics: tuple[MetricValue, ...]
    threshold_results: tuple[Mapping[str, Any], ...]
    counts: Mapping[str, int] = field(default_factory=dict)
    missing_categories: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict.value,
            "reasons": list(self.reasons),
            "metrics": [m.to_dict() for m in self.metrics],
            "threshold_results": [dict(t) for t in self.threshold_results],
            "counts": dict(self.counts),
            "missing_categories": list(self.missing_categories),
        }
