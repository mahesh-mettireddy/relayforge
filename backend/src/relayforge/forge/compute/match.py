"""compute.match_records: keyed join of two record sets with exact decimal comparison (ADR-21, D-A13).

Pure and deterministic. No clock, no randomness, no I/O, no floats. The same inputs always give byte-identical
output. The category of every key is independent of the order of the input records. Row indexes refer to the
position of a record in its input list, so they follow that order.

Rules, applied per key in code point order:
  * A key that occurs more than once on a side is a duplicate. Its records are classified and not compared.
  * A key on one side only is missing on the other side.
  * Currencies are compared first. Amounts in different currencies are not comparable, so no difference is
    computed (`currency_mismatch`).
  * Amounts are compared with exact Decimal arithmetic. `|left - right| <= tolerance` is a match. The default
    tolerance is exactly zero.

Conservation: every input record index appears in exactly one entry, and every key in exactly one entry.
`counts.records_classified` equals `left_records + right_records`.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, Inexact, localcontext
from enum import StrEnum
from typing import Any

MAX_RECORDS_PER_SIDE = 50_000
_AMOUNT = re.compile(r"-?\d{1,38}(\.\d{1,38})?")
_CURRENCY = re.compile(r"[A-Za-z]{3}")
_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")


class MatchInputError(ValueError):
    """The input is not acceptable. The computation fails instead of guessing."""


class Category(StrEnum):
    MATCHED = "matched"
    AMOUNT_MISMATCH = "amount_mismatch"
    CURRENCY_MISMATCH = "currency_mismatch"
    MISSING_IN_LEFT = "missing_in_left"
    MISSING_IN_RIGHT = "missing_in_right"
    DUPLICATE_IN_LEFT = "duplicate_in_left"
    DUPLICATE_IN_RIGHT = "duplicate_in_right"
    DUPLICATE_IN_BOTH = "duplicate_in_both"


@dataclass(frozen=True)
class MatchSpec:
    key_field: str = "trade_ref"
    amount_field: str = "amount"
    currency_field: str = "currency"
    tolerance: Decimal = Decimal(0)

    def __post_init__(self) -> None:
        for f in (self.key_field, self.amount_field, self.currency_field):
            if not _FIELD.fullmatch(f):
                raise MatchInputError("bad field name")
        if not self.tolerance.is_finite() or self.tolerance < 0:
            raise MatchInputError("tolerance must be a finite non-negative decimal")


@dataclass(frozen=True)
class _Rec:
    index: int
    amount: Decimal
    currency: str


def parse_amount(value: object, what: str = "amount") -> Decimal:
    """Strings and integers only. A float has already lost exactness, so it is refused."""
    if isinstance(value, bool) or not isinstance(value, str | int):
        raise MatchInputError(f"{what} must be a decimal string")
    text = str(value)
    if not _AMOUNT.fullmatch(text):
        raise MatchInputError(f"{what} is not a plain decimal")
    return Decimal(text)


def _parse_side(records: Sequence[Mapping[str, Any]], spec: MatchSpec, side: str) -> dict[str, list[_Rec]]:
    if len(records) > MAX_RECORDS_PER_SIDE:
        raise MatchInputError(f"{side}: too many records")
    out: dict[str, list[_Rec]] = defaultdict(list)
    for i, rec in enumerate(records):
        if not isinstance(rec, Mapping):
            raise MatchInputError(f"{side}[{i}]: not an object")
        key, ccy = rec.get(spec.key_field), rec.get(spec.currency_field)
        if not isinstance(key, str) or not key.strip():
            raise MatchInputError(f"{side}[{i}]: missing key")
        if not isinstance(ccy, str) or not _CURRENCY.fullmatch(ccy.strip()):
            raise MatchInputError(f"{side}[{i}]: bad currency")
        amount = parse_amount(rec.get(spec.amount_field), f"{side}[{i}].{spec.amount_field}")
        out[key.strip()].append(_Rec(i, amount, ccy.strip().upper()))
    return out


def _fixed(d: Decimal) -> str:
    return format(d, "f")


def match_records(
    left: Sequence[Mapping[str, Any]], right: Sequence[Mapping[str, Any]], spec: MatchSpec
) -> dict[str, Any]:
    lm, rm = _parse_side(left, spec, "left"), _parse_side(right, spec, "right")
    counts = {c.value: 0 for c in Category}
    entries: list[dict[str, Any]] = []
    with localcontext() as dec:
        dec.prec = 100  # amounts have at most 77 digits, so every subtraction is exact
        dec.traps[Inexact] = True
        for key in sorted(set(lm) | set(rm)):
            ls, rs = lm.get(key, []), rm.get(key, [])
            entry: dict[str, Any] = {
                "key": key, "left_rows": [r.index for r in ls], "right_rows": [r.index for r in rs],
            }
            if len(ls) > 1 and len(rs) > 1:
                cat = Category.DUPLICATE_IN_BOTH
            elif len(ls) > 1:
                cat = Category.DUPLICATE_IN_LEFT
            elif len(rs) > 1:
                cat = Category.DUPLICATE_IN_RIGHT
            elif not ls:
                cat = Category.MISSING_IN_LEFT
            elif not rs:
                cat = Category.MISSING_IN_RIGHT
            else:
                a, b = ls[0], rs[0]
                if a.currency != b.currency:
                    cat = Category.CURRENCY_MISMATCH
                    entry["left_currency"], entry["right_currency"] = a.currency, b.currency
                else:
                    diff = a.amount - b.amount
                    if abs(diff) > spec.tolerance:
                        cat = Category.AMOUNT_MISMATCH
                        entry.update(left_amount=_fixed(a.amount), right_amount=_fixed(b.amount))
                    else:
                        cat = Category.MATCHED
                    if diff != 0:
                        entry["difference"] = _fixed(diff)
            entry["category"] = cat.value
            counts[cat.value] += 1
            entries.append(entry)
    counts["keys"] = len(entries)
    counts["left_records"] = len(left)
    counts["right_records"] = len(right)
    counts["records_classified"] = sum(len(e["left_rows"]) + len(e["right_rows"]) for e in entries)
    body = {
        "spec": {
            "key_field": spec.key_field, "amount_field": spec.amount_field,
            "currency_field": spec.currency_field, "tolerance": _fixed(spec.tolerance),
        },
        "counts": counts,
        "entries": entries,
    }
    digest = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    ).hexdigest()
    return {**body, "result_sha256": digest}
