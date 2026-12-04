"""Exact decimals above 28 significant digits in the shadow digest and the grader sums (B3-03, EVAL-08)."""

from decimal import Decimal

import pytest

from relayforge.application.evaluation.grading import ExpectedError, _check_sums, validate_expected
from relayforge.application.shadow.compare import content_digest, exact_sum

BIG = "1234567890123456789012345678901234.01"  # 36 significant digits, differs at the cent
BIGGER = "1234567890123456789012345678901234.02"


def _digest(amount: str) -> str:
    return content_digest([{"k": "a", "amount": amount, "currency": "usd"}], ("k", "amount", "currency"), "amount", "currency")


def test_digest_sees_a_change_at_the_cent_of_a_38_digit_amount():
    assert _digest(BIG) != _digest(BIGGER)
    wide = "9" * 38 + "." + "9" * 38
    assert _digest(wide) != _digest("9" * 38 + "." + "9" * 37 + "8")


def test_digest_still_ignores_a_trailing_zero():
    assert _digest("10.0") == _digest("10.00")


def test_grader_sum_keeps_the_cents():
    assert exact_sum([Decimal(BIG), Decimal("0.02")]) == Decimal("1234567890123456789012345678901234.03")
    assert sum([Decimal(BIG), Decimal("0.02")], Decimal(0)) != Decimal("1234567890123456789012345678901234.03")  # default context


def _expected(total: str, diff: str) -> dict:
    return {
        "unmatched": [{"key": "T1", "category": "AMOUNT_MISMATCH", "difference": diff}],
        "unmatched_count": 1, "missing_records": {"in_ledger": [], "in_settlement": []},
        "matched_count": 0, "total_difference": total,
    }


def test_oracle_total_is_checked_exactly_above_28_digits():
    validate_expected(_expected(BIG, BIG))
    with pytest.raises(ExpectedError):
        validate_expected(_expected(BIGGER, BIG))  # the 29th digit onward differs at the cent


def test_observed_total_difference_differs_at_the_cent():
    result = {"entries": [{"key": "T1", "category": "amount_mismatch", "difference": BIG}]}
    assert _check_sums({"total_difference": BIG}, result).passed is True
    assert _check_sums({"total_difference": BIGGER}, result).passed is False
