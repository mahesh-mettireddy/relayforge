"""Pure comparison of a baseline output with a candidate `compute.match_records` result.

No I/O, no clock. The baseline is read as data in the shape declared by `BaselineFormat`. Nothing here assumes
that the baseline or the candidate is right: it reports where they agree and where they differ.
"""

from __future__ import annotations

import csv
import hashlib
import io
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal, Inexact, InvalidOperation, localcontext
from typing import Any

from relayforge.application.shadow.model import (
    CATEGORY_DIFFERS,
    DIFFERENCE_DIFFERS,
    KEY_ONLY_IN_BASELINE,
    BaselineFormat,
    Disagreement,
)

# `match.py` accepts amounts of up to 38 integer and 38 fractional digits. The default context rounds to 28
# significant digits, so every sum or normalisation of such amounts runs in a local context that holds them
# exactly and refuses a rounded result (EVAL-08, B3-03).
EXACT_PRECISION = 100


@contextmanager
def exact_decimal_context() -> Iterator[None]:
    with localcontext() as ctx:
        ctx.prec = EXACT_PRECISION
        ctx.traps[Inexact] = True
        yield


def exact_sum(values: Sequence[Decimal]) -> Decimal:
    with exact_decimal_context():
        total = Decimal(0)
        for value in values:
            total += value
        return total


class ShadowInputError(Exception):
    """An input is malformed. `code` is the reason code of the INCONCLUSIVE report."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_delimited(text: str, delimiter: str, required: Sequence[str], what: str) -> list[dict[str, str]]:
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        missing = [c for c in required if c not in (reader.fieldnames or [])]
        if missing:
            raise ShadowInputError("INPUT_INVALID", f"{what}: missing columns {missing}")
        rows = []
        for line, row in enumerate(reader, start=2):
            if None in row or any(v is None for v in row.values()):
                raise ShadowInputError("INPUT_INVALID", f"{what}:{line}: wrong number of fields")
            rows.append({k: v for k, v in row.items()})
        return rows
    except csv.Error as exc:
        raise ShadowInputError("INPUT_INVALID", f"{what}: {exc}") from exc


def _norm(field: str, value: object, amount_field: str, currency_field: str) -> str:
    text = str(value).strip()
    if field == amount_field:
        try:
            with exact_decimal_context():
                return format(Decimal(text).normalize(), "f")
        except (InvalidOperation, Inexact) as exc:
            raise ShadowInputError("INPUT_INVALID", "amount is not a decimal") from exc
    if field == currency_field:
        return text.upper()
    return text


def content_digest(
    rows: Sequence[Mapping[str, Any]], fields: Sequence[str], amount_field: str, currency_field: str
) -> str:
    """Order-independent digest of the content of a record set (multiplicity kept)."""
    lines = []
    for row in rows:
        try:
            lines.append("\x1f".join(_norm(f, row[f], amount_field, currency_field) for f in fields))
        except KeyError as exc:
            raise ShadowInputError("INPUT_INVALID", "record without a digest field") from exc
    return sha256_text("\n".join(sorted(lines)))


@dataclass(frozen=True)
class BaselineView:
    left_sha256: str | None
    right_sha256: str | None
    outcomes: Mapping[str, str]  # key -> mapped category, exceptions only
    differences: Mapping[str, Decimal | None]


def parse_baseline(doc: object, fmt: BaselineFormat) -> BaselineView:
    if not isinstance(doc, dict):
        raise ShadowInputError("BASELINE_UNREADABLE", "baseline output is not an object")
    inputs = doc.get(fmt.inputs_field)
    shas: dict[str, str | None] = {}
    for name in (fmt.left_input, fmt.right_input):
        item = inputs.get(name) if isinstance(inputs, dict) else None
        sha = item.get("sha256") if isinstance(item, dict) else None
        shas[name] = sha if isinstance(sha, str) and sha else None
    exceptions = doc.get(fmt.exceptions_field)
    if not isinstance(exceptions, list):
        raise ShadowInputError("BASELINE_UNREADABLE", "baseline output has no exception list")
    outcomes: dict[str, str] = {}
    diffs: dict[str, Decimal | None] = {}
    for item in exceptions:
        if not isinstance(item, dict):
            raise ShadowInputError("BASELINE_UNREADABLE", "baseline exception is not an object")
        key, raw_cat = item.get(fmt.key_field), item.get(fmt.category_field)
        if not isinstance(key, str) or not key or not isinstance(raw_cat, str):
            raise ShadowInputError("BASELINE_UNREADABLE", "baseline exception without key or category")
        if key in outcomes:
            raise ShadowInputError("BASELINE_UNREADABLE", "baseline reports a key twice")
        mapped = fmt.category_map.get(raw_cat)
        if mapped is None:
            raise ShadowInputError("UNKNOWN_BASELINE_CATEGORY", f"category {raw_cat!r} is not mapped")
        outcomes[key] = mapped
        raw_diff = item.get(fmt.difference_field)
        try:
            diffs[key] = Decimal(raw_diff) if isinstance(raw_diff, str) else None
        except InvalidOperation as exc:
            raise ShadowInputError("BASELINE_UNREADABLE", "baseline difference is not a decimal") from exc
    return BaselineView(shas[fmt.left_input], shas[fmt.right_input], outcomes, diffs)


CANDIDATE_COUNT_KEYS = (
    "matched", "amount_mismatch", "currency_mismatch", "missing_in_left", "missing_in_right",
    "duplicate_in_left", "duplicate_in_right", "duplicate_in_both",
)


def candidate_entries(result: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    entries = result.get("entries")
    if not isinstance(entries, list):
        raise ShadowInputError("CANDIDATE_INVALID", "candidate result has no entries")
    out: dict[str, dict[str, Any]] = {}
    for e in entries:
        if not (isinstance(e, dict) and isinstance(e.get("key"), str) and isinstance(e.get("category"), str)):
            raise ShadowInputError("CANDIDATE_INVALID", "candidate entry is malformed")
        if e["key"] in out:
            raise ShadowInputError("CANDIDATE_INVALID", "candidate reports a key twice")
        out[e["key"]] = e
    return out


def compare(
    baseline: BaselineView, candidate: Mapping[str, Any], fmt: BaselineFormat
) -> tuple[int, int, tuple[Disagreement, ...], dict[str, int]]:
    """Returns (compared_keys, agreed_keys, disagreements sorted by key, baseline counts)."""
    cand = candidate_entries(candidate)
    keys = sorted(set(cand) | set(baseline.outcomes))
    disagreements: list[Disagreement] = []
    base_counts: dict[str, int] = {}
    agreed = 0
    for key in keys:
        entry = cand.get(key)
        if entry is None:
            base_cat = baseline.outcomes[key]
            base_counts[base_cat] = base_counts.get(base_cat, 0) + 1
            disagreements.append(Disagreement(key, KEY_ONLY_IN_BASELINE, base_cat, "absent"))
            continue
        base_cat = baseline.outcomes.get(key, fmt.matched_category)
        base_counts[base_cat] = base_counts.get(base_cat, 0) + 1
        cat = entry["category"]
        if base_cat != cat:
            shown = ("left_currency", "right_currency", "difference")
            detail: dict[str, Any] = {k: entry[k] for k in shown if k in entry}
            disagreements.append(Disagreement(key, CATEGORY_DIFFERS, base_cat, cat, detail))
            continue
        if cat == "amount_mismatch":
            base_diff = baseline.differences.get(key)
            cand_diff = entry.get("difference")
            if base_diff is not None and (cand_diff is None or Decimal(cand_diff) != base_diff):
                disagreements.append(Disagreement(
                    key, DIFFERENCE_DIFFERS, base_cat, cat,
                    {"baseline_difference": format(base_diff, "f"), "candidate_difference": cand_diff}))
                continue
        agreed += 1
    return len(keys), agreed, tuple(disagreements), dict(sorted(base_counts.items()))
