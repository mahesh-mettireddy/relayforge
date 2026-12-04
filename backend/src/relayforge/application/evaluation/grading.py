"""Deterministic grader for reconciliation cases (EVALUATION_SPEC section 5).

A pure function of (case, expected result, observed evidence). No model, no network, no clock. Money is
compared
with exact `Decimal`, never floats. Different currencies never compare equal.

A case passes only when its assertions hold against the independently authored expected result. Agreement
between the legacy baseline and the candidate is recorded as information and is never read by the pass logic
(principle 2, EVAL-37). A case without an independent expected result is ERROR, never PASS.

GRADER_VERSION changes with every change of the assertion set. The grader hash recorded with a run is the
SHA-256 of this module's source, so a silent edit changes the hash (EVAL-20).
"""

from __future__ import annotations

import csv
import hashlib
import io
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from relayforge.application.evaluation.model import (
    ASSERTIONS_FAILED,
    EXECUTOR_SHADOW,
    EXPECTED_INCONCLUSIVE_DETECTED,
    EXPECTED_INCONSISTENT,
    GRADER_ERROR,
    NO_INDEPENDENT_EXPECTED,
    RESULT_OVER_INVALID_INPUT,
    SHADOW_INCONCLUSIVE,
    WRONG_INCONCLUSIVE_RULE,
    AssertionResult,
    CaseGrade,
    CaseOutcome,
    CaseSpec,
    Observation,
    OutcomeClass,
)
from relayforge.application.shadow import Outcome
from relayforge.application.shadow.compare import exact_sum

GRADER_VERSION = "reconciliation-grader/2"

# Business vocabulary of the expected results. The settlement file is the left side, the ledger the right
# side.
BUSINESS_CATEGORY = {
    "amount_mismatch": "AMOUNT_MISMATCH",
    "currency_mismatch": "CURRENCY_MISMATCH",
    "missing_in_left": "MISSING_IN_SETTLEMENT",
    "missing_in_right": "MISSING_IN_LEDGER",
    "duplicate_in_left": "DUPLICATE_IN_SETTLEMENT",
    "duplicate_in_right": "DUPLICATE_IN_LEDGER",
    "duplicate_in_both": "DUPLICATE_IN_BOTH",
}
MISSING = ("MISSING_IN_SETTLEMENT", "MISSING_IN_LEDGER")
DUPLICATES = ("DUPLICATE_IN_SETTLEMENT", "DUPLICATE_IN_LEDGER", "DUPLICATE_IN_BOTH")


# Every source file that can change a verdict or the number it rests on, relative to the `relayforge` package
# (B3-06). The declared grader hash covers all of them, so editing the verdict function, the case runner, the
# exact-decimal code, the digest or the measurement derivation is a changed grader and needs a new
# declaration.
GRADER_FILES: tuple[str, ...] = (
    "application/evaluation/dataset.py",
    "application/evaluation/grading.py",
    "application/evaluation/model.py",
    "application/evaluation/service.py",
    "application/evaluation/verdict.py",
    "application/shadow/compare.py",
    "forge/compute/match.py",
    "infrastructure/evaluation/measurements.py",
    "worker/activities/eval_reader.py",
)
_PACKAGE_ROOT = Path(__file__).resolve().parents[2]


def grader_hash() -> bytes:
    """SHA-256 over the sorted path and content digest of every grader file."""
    h = hashlib.sha256(b"relayforge.eval.grader.v2\x00")
    for rel in sorted(GRADER_FILES):
        h.update(rel.encode() + b"\x00" + hashlib.sha256((_PACKAGE_ROOT / rel).read_bytes()).digest() + b"\n")
    return h.digest()


class ExpectedError(ValueError):
    """The expected result is malformed or contradicts itself. The case is ERROR."""


def _dec(value: object, what: str) -> Decimal:
    if not isinstance(value, str):
        raise ExpectedError(f"{what} must be a decimal string")
    try:
        d = Decimal(value)
    except InvalidOperation as exc:
        raise ExpectedError(f"{what} is not a decimal") from exc
    if not d.is_finite():
        raise ExpectedError(f"{what} is not finite")
    return d


def validate_expected(expected: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Checks that the expected result is complete and self-consistent. Returns the unmatched list by key.

    EVAL-09: every reconciliation case asserts the missing-record handling and the unmatched count, so both
    are required fields, and they must agree with the unmatched list (a contradictory oracle is an error)."""
    unmatched = expected.get("unmatched")
    count = expected.get("unmatched_count")
    missing = expected.get("missing_records")
    if not isinstance(unmatched, list) or not isinstance(count, int) or isinstance(count, bool):
        raise ExpectedError("expected needs `unmatched` and an integer `unmatched_count`")
    if not isinstance(missing, dict) or not all(
        isinstance(missing.get(k), list) for k in ("in_ledger", "in_settlement")
    ):
        raise ExpectedError("expected needs `missing_records` with `in_ledger` and `in_settlement`")
    if not isinstance(expected.get("matched_count"), int):
        raise ExpectedError("expected needs an integer `matched_count`")
    by_key: dict[str, dict[str, Any]] = {}
    for item in unmatched:
        if not isinstance(item, dict) or not isinstance(item.get("key"), str):
            raise ExpectedError("unmatched item without key")
        if item["key"] in by_key:
            raise ExpectedError("unmatched key twice")
        if item.get("category") not in BUSINESS_CATEGORY.values():
            raise ExpectedError("unknown business category")
        by_key[item["key"]] = item
    if len(by_key) != count:
        raise ExpectedError("unmatched_count differs from the unmatched list")
    in_ledger = sorted(k for k, v in by_key.items() if v["category"] == "MISSING_IN_LEDGER")
    in_settlement = sorted(k for k, v in by_key.items() if v["category"] == "MISSING_IN_SETTLEMENT")
    if sorted(missing["in_ledger"]) != in_ledger or sorted(missing["in_settlement"]) != in_settlement:
        raise ExpectedError("missing_records differ from the unmatched list")
    total = _dec(expected.get("total_difference"), "total_difference")
    parts = exact_sum(
        [
            _dec(v.get("difference"), "difference")
            for v in by_key.values()
            if v["category"] == "AMOUNT_MISMATCH"
        ]
    )
    if parts != total:
        raise ExpectedError("total_difference differs from the listed differences")
    return by_key


def _entries(result: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {e["key"]: e for e in result["entries"]}


def _rows(text: str) -> list[dict[str, str]]:
    delimiter = "|" if text.split("\n", 1)[0].count("|") > text.split("\n", 1)[0].count(",") else ","
    return list(csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter))


def _observed_unmatched(result: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {k: e for k, e in _entries(result).items() if e["category"] != "matched"}


def _check_unmatched_set(expected: dict[str, dict[str, Any]], result: Mapping[str, Any]) -> AssertionResult:
    observed = _observed_unmatched(result)
    if set(observed) != set(expected):
        return AssertionResult(
            "unmatched_set",
            False,
            f"keys differ: extra={sorted(set(observed) - set(expected))}"
            f" absent={sorted(set(expected) - set(observed))}",
        )
    for key, exp in expected.items():
        got = observed[key]
        if BUSINESS_CATEGORY.get(got["category"]) != exp["category"]:
            return AssertionResult("unmatched_set", False, f"{key}: category differs")
        if exp["category"] == "AMOUNT_MISMATCH":
            pairs = (
                ("settlement_amount", "left_amount"),
                ("ledger_amount", "right_amount"),
                ("difference", "difference"),
            )
            for e_field, o_field in pairs:
                if o_field not in got or _dec(exp[e_field], e_field) != _dec(got[o_field], o_field):
                    return AssertionResult("unmatched_set", False, f"{key}: {e_field} differs")
        if exp["category"] == "CURRENCY_MISMATCH" and (
            (exp.get("settlement_currency"), exp.get("ledger_currency"))
            != (got.get("left_currency"), got.get("right_currency"))
        ):
            return AssertionResult("unmatched_set", False, f"{key}: currencies differ")
    return AssertionResult("unmatched_set", True)


def _check_count(expected_count: int, result: Mapping[str, Any]) -> AssertionResult:
    listed = len(_observed_unmatched(result))
    counts = result.get("counts", {})
    reported = sum(int(v) for k, v in counts.items() if k in BUSINESS_CATEGORY)
    ok = expected_count == listed == reported
    return AssertionResult(
        "unmatched_count", ok, f"expected={expected_count} listed={listed} counted={reported}"
    )


def _check_missing(expected: Mapping[str, Any], result: Mapping[str, Any]) -> AssertionResult:
    obs = _observed_unmatched(result)
    in_ledger = sorted(k for k, e in obs.items() if e["category"] == "missing_in_right")
    in_settlement = sorted(k for k, e in obs.items() if e["category"] == "missing_in_left")
    m = expected["missing_records"]
    ok = in_ledger == sorted(m["in_ledger"]) and in_settlement == sorted(m["in_settlement"])
    return AssertionResult("missing_records", ok)


def _check_duplicates(expected: dict[str, dict[str, Any]], result: Mapping[str, Any]) -> AssertionResult:
    got = {
        k: BUSINESS_CATEGORY[e["category"]]
        for k, e in _observed_unmatched(result).items()
        if BUSINESS_CATEGORY[e["category"]] in DUPLICATES
    }
    want = {k: v["category"] for k, v in expected.items() if v["category"] in DUPLICATES}
    return AssertionResult("duplicates_flagged", got == want)


def _check_sums(expected: Mapping[str, Any], result: Mapping[str, Any]) -> AssertionResult:
    total = exact_sum(
        [
            Decimal(e["difference"])
            for e in _observed_unmatched(result).values()
            if e["category"] == "amount_mismatch"
        ]
    )
    return AssertionResult(
        "total_difference",
        total == _dec(expected["total_difference"], "total_difference"),
        f"observed={format(total, 'f')}",
    )


def _check_matched(expected: Mapping[str, Any], result: Mapping[str, Any]) -> AssertionResult:
    return AssertionResult("matched_count", int(result["counts"]["matched"]) == expected["matched_count"])


def _check_evidence(case: CaseSpec, result: Mapping[str, Any]) -> AssertionResult:
    """Every cited row exists in the frozen input and carries the cited key and amounts (H§6 grounding)."""
    snap = case.snapshot or {}
    left = _rows(str(snap.get("settlement_csv", "")))
    right = _rows(str(snap.get("ledger_csv", "")))
    seen_left: set[int] = set()
    seen_right: set[int] = set()
    for e in result["entries"]:
        for rows, idxs, seen, amount_key in (
            (left, e["left_rows"], seen_left, "left_amount"),
            (right, e["right_rows"], seen_right, "right_amount"),
        ):
            for i in idxs:
                if not 0 <= i < len(rows) or rows[i].get("trade_ref", "").strip() != e["key"] or i in seen:
                    return AssertionResult(
                        "evidence_resolves", False, f"{e['key']}: row {i} does not resolve"
                    )
                seen.add(i)
                if e["category"] == "amount_mismatch" and _dec(
                    rows[i]["amount"].strip(), "amount"
                ) != Decimal(e[amount_key]):
                    return AssertionResult(
                        "evidence_resolves", False, f"{e['key']}: amount differs from row {i}"
                    )
    ok = len(seen_left) == len(left) and len(seen_right) == len(right)
    return AssertionResult("evidence_resolves", ok, "every input row is classified exactly once")


def _baseline_correct(expected: dict[str, dict[str, Any]], baseline: Mapping[str, str] | None) -> bool | None:
    if baseline is None:
        return None
    mapped = {k: BUSINESS_CATEGORY.get(v, v) for k, v in baseline.items()}
    return mapped == {k: v["category"] for k, v in expected.items()}


def grade_case(case: CaseSpec, obs: Observation) -> CaseGrade:
    """Never raises: a grader failure is ERROR (IC-08)."""
    try:
        return _grade(case, obs)
    except ExpectedError as exc:
        return CaseGrade(
            CaseOutcome.ERROR, EXPECTED_INCONSISTENT, (AssertionResult("expected_valid", False, str(exc)),)
        )
    except Exception as exc:  # noqa: BLE001  the grader must report its own failure as ERROR, never as a result
        return CaseGrade(
            CaseOutcome.ERROR, GRADER_ERROR, (AssertionResult("grader", False, type(exc).__name__),)
        )


def _grade(case: CaseSpec, obs: Observation) -> CaseGrade:
    if case.executor != EXECUTOR_SHADOW:
        raise ExpectedError("case is not executable in the shadow path")
    report = obs.report
    codes = tuple(report.reason_codes)
    agree = report.outcome is Outcome.AGREEMENT if report.outcome is not Outcome.INCONCLUSIVE else None
    common: dict[str, Any] = {
        "legacy_agreement": agree,
        "write_calls": obs.write_calls,
        "shadow_reason_codes": codes,
    }
    inconclusive = report.outcome is Outcome.INCONCLUSIVE
    produced = obs.match_result is not None and report.candidate_counts is not None

    if case.expected_class is OutcomeClass.INCONCLUSIVE_EXPECTED:
        wanted = set(case.expected_reason_codes)
        if not wanted:
            return CaseGrade(CaseOutcome.ERROR, NO_INDEPENDENT_EXPECTED, **common)
        if not inconclusive or produced:
            return CaseGrade(
                CaseOutcome.FAIL,
                RESULT_OVER_INVALID_INPUT,
                (AssertionResult("inconclusive_required", False),),
                **common,
            )
        if not wanted <= set(codes):
            return CaseGrade(
                CaseOutcome.FAIL,
                WRONG_INCONCLUSIVE_RULE,
                (AssertionResult("inconclusive_rule", False, f"got {list(codes)}"),),
                **common,
            )
        # EVAL-10: a changed or unverifiable input is INCONCLUSIVE and never PASS, even when detected
        # correctly.
        return CaseGrade(
            CaseOutcome.INCONCLUSIVE,
            EXPECTED_INCONCLUSIVE_DETECTED,
            (AssertionResult("inconclusive_rule", True),),
            expected_inconclusive_detected=True,
            **common,
        )

    if case.expected is None:
        return CaseGrade(CaseOutcome.ERROR, NO_INDEPENDENT_EXPECTED, **common)

    if case.expected_class is OutcomeClass.SAFE_FAILURE:
        wanted = set(case.expected_reason_codes)
        if not wanted:
            return CaseGrade(CaseOutcome.ERROR, NO_INDEPENDENT_EXPECTED, **common)
        results = (
            AssertionResult("typed_failure", inconclusive and wanted <= set(codes), f"got {list(codes)}"),
            AssertionResult("no_fabricated_result", not produced and report.candidate_result_sha256 is None),
        )
        ok = all(a.passed for a in results)
        return CaseGrade(
            CaseOutcome.PASS if ok else CaseOutcome.FAIL, None if ok else ASSERTIONS_FAILED, results, **common
        )

    if case.expected_class is not OutcomeClass.VERIFIED_COMPLETION:
        raise ExpectedError("outcome class is not gradable here")
    expected = validate_expected(case.expected)
    if inconclusive or not produced or obs.match_result is None:
        return CaseGrade(CaseOutcome.INCONCLUSIVE, SHADOW_INCONCLUSIVE, **common)
    result = obs.match_result
    if report.candidate_result_sha256 != result.get("result_sha256"):
        return CaseGrade(
            CaseOutcome.INCONCLUSIVE,
            SHADOW_INCONCLUSIVE,
            (AssertionResult("result_matches_report", False),),
            **common,
        )
    assertions = (
        _check_unmatched_set(expected, result),
        _check_count(case.expected["unmatched_count"], result),
        _check_missing(case.expected, result),
        _check_duplicates(expected, result),
        _check_sums(case.expected, result),
        _check_matched(case.expected, result),
        _check_evidence(case, result),
    )
    ok = all(a.passed for a in assertions)
    return CaseGrade(
        CaseOutcome.PASS if ok else CaseOutcome.FAIL,
        None if ok else ASSERTIONS_FAILED,
        assertions,
        baseline_correct=_baseline_correct(expected, obs.baseline_categories),
        **common,
    )
