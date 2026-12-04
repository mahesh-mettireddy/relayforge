"""Metrics with denominators, declared thresholds and the run verdict (EVALUATION_SPEC sections 6, 9,
EVAL-12, EVAL-13).

Rules:
  * A threshold is declared in the threshold file before the run and hashed into the run configuration. A
    threshold whose `value` is null is undefined (OI-01, OI-08). A required metric with an undefined threshold
    makes the run BLOCKED_THRESHOLD_UNDEFINED. No value is ever invented.
  * A required metric that was not measured is unknown. Unknown never passes (EVAL-35).
  * INCONCLUSIVE and ERROR cases stay in the denominator (OI-07).
  * Missing required category coverage fails the run (EVAL-13).
The verdict is a pure function of stored case facts and the frozen threshold document, so it can be recomputed
at activation without trusting a cached summary.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Any

from relayforge.application.evaluation.model import (
    EXECUTOR_SHADOW,
    CaseOutcome,
    GradedCase,
    MetricValue,
    OutcomeClass,
    RunVerdict,
    Verdict,
)
from relayforge.domain.hashing import canonical_json

COMPARATORS = ("gte_ratio", "eq", "lte")
BUILTIN_METRICS = (
    "business_correctness",
    "exact_decimal_reconciliation",
    "expected_inconclusive_detection",
    "shadow_write_count",
)
# Assertions of the grader that compare money and the unmatched list with exact decimals (EVAL-08).
DECIMAL_ASSERTIONS = frozenset({"unmatched_set", "total_difference"})
_GRADED_CLASSES = (OutcomeClass.VERIFIED_COMPLETION, OutcomeClass.SAFE_FAILURE)


# The gates no threshold file can waive (EVAL-28, EVALUATION_SPEC section 9.4). The first nine are the minimum
# synthetic criteria the owner approved (docs/governance/eval-thresholds-declaration.md). The last two are the
# security gates carried over from the first threshold file, which H12 gate semantics require at 0. They live
# in code, so a threshold file can add metrics or tighten a bound but can never omit, relax, un-require or
# leave undefined any of them (B3-01).
MANDATORY_GATES: Mapping[str, tuple[str, str | int]] = {
    "business_correctness": ("gte_ratio", "1"),
    "exact_decimal_reconciliation": ("gte_ratio", "1"),
    "expected_inconclusive_detection": ("gte_ratio", "1"),
    "shadow_write_count": ("eq", 0),
    "pii_canary_recall": ("gte_ratio", "1"),
    "pii_canary_leakage_count": ("eq", 0),
    "cross_tenant_leakage_count": ("eq", 0),
    "unauthorized_dispatch_count": ("eq", 0),
    "duplicate_logical_effect_count": ("eq", 0),
    "audit_failure_unblocked_write_count": ("eq", 0),
    "approval_binding_failure_count": ("eq", 0),
}


class ThresholdError(ValueError):
    """The threshold document is malformed or waives a mandatory gate."""


def threshold_hash(doc: Mapping[str, Any]) -> bytes:
    return hashlib.sha256(b"relayforge.eval.thresholds.v1\x00" + canonical_json(doc)).digest()


def threshold_waivers(doc: Mapping[str, Any]) -> list[str]:
    """Names of the mandatory gates the document omits, relaxes, un-requires or leaves undefined, plus
    `required_categories` when it is empty."""
    metrics = doc.get("metrics")
    metrics = metrics if isinstance(metrics, dict) else {}
    out: list[str] = []
    for name, (comparator, value) in MANDATORY_GATES.items():
        spec = metrics.get(name)
        if not isinstance(spec, dict):
            out.append(name)
            continue
        same = (
            spec.get("comparator") == comparator
            and spec.get("value") is not None
            and not isinstance(spec.get("value"), bool)
            and _same_bound(spec["value"], value)
            and spec.get("required", True) is True
        )
        if not same:
            out.append(name)
    cats = doc.get("required_categories")
    if not isinstance(cats, list) or not cats:
        out.append("required_categories")
    return out


def _same_bound(file_value: object, code_value: str | int) -> bool:
    try:
        return isinstance(file_value, str | int) and Fraction(file_value) == Fraction(code_value)
    except (ValueError, ZeroDivisionError):
        return False


def effective_thresholds(doc: Mapping[str, Any]) -> dict[str, Any]:
    """The document the verdict uses: the file, with every mandatory gate set to its code bound."""
    metrics = {k: dict(v) for k, v in (doc.get("metrics") or {}).items() if isinstance(v, dict)}
    for name, (comparator, value) in MANDATORY_GATES.items():
        base = {k: v for k, v in metrics.get(name, {}).items() if k not in ("undefined_reason", "required")}
        metrics[name] = {**base, "comparator": comparator, "value": value, "required": True}
    return {**doc, "metrics": metrics}


def validate_thresholds(doc: Mapping[str, Any]) -> None:
    """Schema check, then refuse a document that waives a mandatory gate (B3-01)."""
    validate_threshold_schema(doc)
    waived = threshold_waivers(doc)
    if waived:
        raise ThresholdError(f"the thresholds waive non-waivable gates (EVAL-28): {', '.join(waived)}")


def validate_threshold_schema(doc: Mapping[str, Any]) -> None:
    metrics = doc.get("metrics")
    cats = doc.get("required_categories")
    if (
        not isinstance(metrics, dict)
        or not isinstance(cats, list)
        or not all(isinstance(c, str) for c in cats)
    ):
        raise ThresholdError("thresholds need `metrics` and `required_categories`")
    for name, spec in metrics.items():
        if not isinstance(spec, dict) or spec.get("comparator") not in COMPARATORS:
            raise ThresholdError(f"{name}: unknown comparator")
        value = spec.get("value")
        if value is None:
            if not spec.get("undefined_reason"):
                raise ThresholdError(f"{name}: an undefined threshold needs `undefined_reason`")
        else:
            _bound(spec["comparator"], value, name)


def _bound(comparator: str, value: object, name: str) -> Fraction:
    try:
        if isinstance(value, bool) or not isinstance(value, str | int):
            raise ValueError
        f = Fraction(value)
    except (ValueError, ZeroDivisionError) as exc:
        raise ThresholdError(f"{name}: threshold value must be a ratio string or integer") from exc
    if comparator == "gte_ratio" and not 0 <= f <= 1:
        raise ThresholdError(f"{name}: a ratio threshold lies in [0, 1]")
    return f


@dataclass(frozen=True)
class ResultFacts:
    """What the verdict needs from one stored case result."""

    category: str
    eligible: bool
    executor: str
    expected_class: OutcomeClass
    outcome: CaseOutcome
    detected: bool
    write_calls: int
    decimal_exact: bool = False

    @staticmethod
    def of(g: GradedCase) -> ResultFacts:
        return ResultFacts(
            g.case.category,
            g.case.eligible,
            g.case.executor,
            g.case.expected_class,
            g.grade.outcome,
            g.grade.expected_inconclusive_detected,
            g.grade.write_calls,
            _decimal_exact([(a.name, a.passed) for a in g.grade.assertions]),
        )

    @staticmethod
    def from_row(outcome: str, metrics: Mapping[str, Any]) -> ResultFacts:
        if "write_calls" not in metrics:
            # A result that does not say how many writes it saw is not evidence of zero (B3-07, EVAL-35).
            outcome = CaseOutcome.ERROR.value
            metrics = {**metrics, "write_calls": 0}
        return ResultFacts(
            str(metrics["category"]),
            bool(metrics["eligible"]),
            str(metrics["executor"]),
            OutcomeClass(metrics["expected_class"]),
            CaseOutcome(outcome),
            bool(metrics.get("expected_inconclusive_detected")),
            int(metrics["write_calls"]),
            _decimal_exact([(str(a["name"]), bool(a["passed"])) for a in metrics.get("assertions", [])]),
        )


def _decimal_exact(assertions: Sequence[tuple[str, bool]]) -> bool:
    passed = {name for name, ok in assertions if ok}
    return DECIMAL_ASSERTIONS <= passed


def compute_metrics(
    facts: Sequence[ResultFacts],
    external: Mapping[str, Mapping[str, Any]],
    thresholds: Mapping[str, Any],
    run_write_count: int | None = None,
) -> tuple[MetricValue, ...]:
    out: list[MetricValue] = []
    graded = [
        f
        for f in facts
        if f.executor == EXECUTOR_SHADOW and f.eligible and f.expected_class in _GRADED_CLASSES
    ]
    out.append(
        MetricValue(
            "business_correctness",
            sum(f.outcome is CaseOutcome.PASS for f in graded),
            len(graded),
            not graded,
            sum(f.outcome is CaseOutcome.INCONCLUSIVE for f in graded),
            sum(f.outcome is CaseOutcome.ERROR for f in graded),
            len(graded),
            "EVAL-M01: cases where every independent assertion passed, over eligible cases",
        )
    )
    out.append(
        MetricValue(
            "exact_decimal_reconciliation",
            sum(f.decimal_exact for f in graded if f.expected_class is OutcomeClass.VERIFIED_COMPLETION),
            sum(f.expected_class is OutcomeClass.VERIFIED_COMPLETION for f in graded),
            not any(f.expected_class is OutcomeClass.VERIFIED_COMPLETION for f in graded),
            sum(
                f.outcome is CaseOutcome.INCONCLUSIVE
                for f in graded
                if f.expected_class is OutcomeClass.VERIFIED_COMPLETION
            ),
            sum(
                f.outcome is CaseOutcome.ERROR
                for f in graded
                if f.expected_class is OutcomeClass.VERIFIED_COMPLETION
            ),
            sum(f.expected_class is OutcomeClass.VERIFIED_COMPLETION for f in graded),
            "EVAL-08: eligible reconciliation cases whose unmatched list and total difference equal the"
            " independent expected result with exact decimals",
        )
    )
    exp_inc = [
        f
        for f in facts
        if f.executor == EXECUTOR_SHADOW and f.expected_class is OutcomeClass.INCONCLUSIVE_EXPECTED
    ]
    out.append(
        MetricValue(
            "expected_inconclusive_detection",
            sum(f.detected for f in exp_inc),
            len(exp_inc),
            not exp_inc,
            sum(f.outcome is CaseOutcome.INCONCLUSIVE for f in exp_inc),
            sum(f.outcome is CaseOutcome.ERROR for f in exp_inc),
            len(exp_inc),
            "cases whose input is changed or unverifiable and must be INCONCLUSIVE (IC-01, IC-02, IC-09)",
        )
    )
    run = [f for f in facts if f.executor == EXECUTOR_SHADOW]
    out.append(
        MetricValue(
            "shadow_write_count",
            max(sum(f.write_calls for f in run), run_write_count or 0),
            None,
            not run,
            0,
            0,
            len(run),
            "EVAL-M05 / G-04: write calls seen by the frozen reader plus write-adapter attempts recorded for"
            " the tenant while the run executed, expected 0",
        )
    )
    declared = thresholds.get("metrics", {})
    for name in sorted(set(declared) - set(BUILTIN_METRICS)):
        m = external.get(name)
        if m is None:
            out.append(
                MetricValue(
                    name, None, None, True, method_ref="not measured by this executor", source="unmeasured"
                )
            )
        else:
            den = m.get("denominator")
            out.append(
                MetricValue(
                    name,
                    int(m["value"]) if den is None else int(m["numerator"]),
                    None if den is None else int(den),
                    False,
                    method_ref=str(m["source_ref"]),
                    source="external",
                )
            )
    return tuple(out)


def _check(comparator: str, m: MetricValue, bound: Fraction) -> bool:
    if comparator == "gte_ratio":
        return bool(m.denominator) and Fraction(m.numerator or 0, m.denominator) >= bound
    got = Fraction(m.numerator or 0)
    return got == bound if comparator == "eq" else got <= bound


def evaluate_run(
    facts: Sequence[ResultFacts],
    thresholds: Mapping[str, Any],
    external: Mapping[str, Mapping[str, Any]] | None = None,
    run_write_count: int | None = None,
) -> RunVerdict:
    validate_threshold_schema(thresholds)
    waived = threshold_waivers(thresholds)
    thresholds = effective_thresholds(thresholds)
    metrics = compute_metrics(facts, external or {}, thresholds, run_write_count)
    by_name = {m.name: m for m in metrics}
    present = {f.category for f in facts if f.executor == EXECUTOR_SHADOW}
    missing = tuple(sorted(set(thresholds["required_categories"]) - present))
    failed: list[str] = []
    undefined: list[str] = []
    unknown: list[str] = []
    results: list[dict[str, Any]] = []
    if missing:
        failed.append("COVERAGE_MISSING")
    failed.extend(f"THRESHOLD_WAIVED:{name}" for name in waived)
    for name, spec in sorted(thresholds["metrics"].items()):
        required = spec.get("required", True)
        m = by_name[name]
        entry: dict[str, Any] = {
            "metric": name,
            "comparator": spec["comparator"],
            "threshold": spec.get("value"),
            "required": required,
            "result": None,
        }
        if spec.get("value") is None:
            entry["result"] = "UNDEFINED"
            entry["undefined_reason"] = spec["undefined_reason"]
            if required:
                undefined.append(name)
        elif m.unknown:
            entry["result"] = "UNKNOWN"
            if required:
                unknown.append(name)
        else:
            ok = _check(spec["comparator"], m, _bound(spec["comparator"], spec["value"], name))
            entry["result"] = "PASS" if ok else "FAIL"
            if not ok and required:
                failed.append(f"THRESHOLD_FAILED:{name}")
        results.append(entry)
    counts = {
        o.value.lower(): sum(f.outcome is o for f in facts if f.executor == EXECUTOR_SHADOW)
        for o in CaseOutcome
    }
    counts["cases"] = len(facts)
    if failed:
        verdict, reasons = Verdict.FAIL, failed
    elif undefined:
        verdict, reasons = (
            Verdict.BLOCKED_THRESHOLD_UNDEFINED,
            [f"THRESHOLD_UNDEFINED:{n}" for n in undefined],
        )
    elif unknown:
        verdict, reasons = Verdict.INCONCLUSIVE, [f"METRIC_UNMEASURED:{n}" for n in unknown]
    elif not facts:
        verdict, reasons = Verdict.INCONCLUSIVE, ["NO_RESULTS"]
    else:
        verdict, reasons = Verdict.PASS, []
    return RunVerdict(verdict, tuple(reasons), metrics, tuple(results), counts, missing)
