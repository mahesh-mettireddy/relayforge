"""Baseline settlement reconciliation: the example customer's existing process (D-A13, ADR-21).

This script stands in for the process a customer already runs. RelayForge never runs it. An operator, or a
scheduled job in the customer's environment, runs it and RelayForge reads the output file through the file
adapter, so the baseline is versioned by its connector revision.

Behavior of this existing process, documented so shadow comparisons can be interpreted:
  * Keyed join of the settlement file and the ledger snapshot on `trade_ref`.
  * Exact decimal comparison of amounts, no tolerance (floats are never used).
  * A key that appears more than once on either side is reported as a duplicate and is not compared.
  * Currency is NOT compared. This is a known limitation of the legacy process. A candidate that checks
    currency will disagree with it, and the disagreement is a finding, not proof that either side is right.

The output is deterministic: no timestamps, sorted keys, sorted exceptions. The same inputs always produce
byte-identical output. The output records the SHA-256 of both inputs so a comparison can verify that the
baseline and the candidate used the same snapshot.

Usage:
    python baseline.py --settlement data/settlement_2026-12-01.csv --ledger data/ledger_2026-12-01.csv \
        --output out/baseline_result.json
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
import tempfile
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

BASELINE_VERSION = "1.0.0"
SETTLEMENT_COLUMNS = ("trade_ref", "account_id", "settle_date", "amount", "currency")
LEDGER_COLUMNS = ("trade_ref", "account_id", "business_date", "amount", "currency")


class InputError(Exception):
    """The input is malformed. The baseline fails instead of guessing."""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def read_rows(path: Path, required: tuple[str, ...], delimiter: str) -> list[dict[str, str]]:
    try:
        with path.open(newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f, delimiter=delimiter, strict=True)
            missing = [c for c in required if c not in (reader.fieldnames or [])]
            if missing:
                raise InputError(f"{path.name}: missing columns {missing}")
            rows = []
            for line, row in enumerate(reader, start=2):
                if None in row or any(v is None for v in row.values()):
                    raise InputError(f"{path.name}:{line}: wrong number of fields")
                rows.append(row)
            return rows
    except (UnicodeDecodeError, csv.Error) as e:
        raise InputError(f"{path.name}: {e}") from e


def parse_amount(path: Path, ref: str, text: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation as e:
        raise InputError(f"{path.name}: {ref}: invalid amount {text!r}") from e
    if not value.is_finite():
        raise InputError(f"{path.name}: {ref}: invalid amount {text!r}")
    return value


def group(path: Path, rows: list[dict[str, str]]) -> dict[str, list[Decimal]]:
    out: dict[str, list[Decimal]] = defaultdict(list)
    for row in rows:
        ref = row["trade_ref"].strip()
        if not ref:
            raise InputError(f"{path.name}: empty trade_ref")
        out[ref].append(parse_amount(path, ref, row["amount"].strip()))
    return out


def reconcile(settlement_path: Path, ledger_path: Path, delimiter: str | None = None) -> dict[str, Any]:
    delim = delimiter or ("|" if settlement_path.suffix == ".psv" else ",")
    s_rows = read_rows(settlement_path, SETTLEMENT_COLUMNS, delim)
    l_rows = read_rows(ledger_path, LEDGER_COLUMNS, ",")
    dates = {r["settle_date"] for r in s_rows}
    if len(dates) != 1:
        raise InputError(f"{settlement_path.name}: expected exactly one settle_date, got {sorted(dates)}")
    s, ledger = group(settlement_path, s_rows), group(ledger_path, l_rows)

    exceptions: list[dict[str, str | None]] = []
    matched = 0
    for ref in sorted(set(s) | set(ledger)):
        sa, la = s.get(ref, []), ledger.get(ref, [])
        base: dict[str, str | None] = {"trade_ref": ref, "settlement_amount": None, "ledger_amount": None,
                                       "difference": None}
        if len(sa) > 1 or len(la) > 1:
            side = "settlement" if len(sa) > 1 else "ledger"
            exceptions.append({**base, "category": f"duplicate_in_{side}",
                               "settlement_amount": ",".join(f"{a:.2f}" for a in sa) or None,
                               "ledger_amount": ",".join(f"{a:.2f}" for a in la) or None})
        elif not la:
            exceptions.append({**base, "category": "missing_in_ledger", "settlement_amount": f"{sa[0]:.2f}"})
        elif not sa:
            exceptions.append({**base, "category": "missing_in_settlement", "ledger_amount": f"{la[0]:.2f}"})
        elif sa[0] != la[0]:
            exceptions.append({**base, "category": "amount_mismatch", "settlement_amount": f"{sa[0]:.2f}",
                               "ledger_amount": f"{la[0]:.2f}", "difference": f"{sa[0] - la[0]:.2f}"})
        else:
            matched += 1

    def count(category: str) -> int:
        return sum(1 for e in exceptions if e["category"] == category)

    return {
        "baseline": "settlement-reconciliation-legacy",
        "baseline_version": BASELINE_VERSION,
        "synthetic": True,
        "business_date": next(iter(dates)),
        "inputs": {
            "settlement": {"file": settlement_path.name, "sha256": sha256_file(settlement_path),
                           "rows": len(s_rows)},
            "ledger": {"file": ledger_path.name, "sha256": sha256_file(ledger_path), "rows": len(l_rows)},
        },
        "rules": {"amount_tolerance": "0.00", "currency_checked": False,
                  "duplicates": "reported, not compared"},
        "counts": {
            "matched": matched,
            "amount_mismatch": count("amount_mismatch"),
            "missing_in_ledger": count("missing_in_ledger"),
            "missing_in_settlement": count("missing_in_settlement"),
            "duplicate_in_settlement": count("duplicate_in_settlement"),
            "duplicate_in_ledger": count("duplicate_in_ledger"),
        },
        "exceptions": exceptions,
    }


def write_atomic(path: Path, result: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".baseline-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, indent=2, sort_keys=True)
            f.write("\n")
            # mkstemp creates 0600. The output is read by another account (the worker container), and the data is
            # synthetic, so it is made world readable like the other example files.
            os.fchmod(f.fileno(), 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--settlement", type=Path, required=True)
    ap.add_argument("--ledger", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--delimiter", choices=[",", "|"], help="settlement delimiter (default by extension)")
    args = ap.parse_args(argv)
    try:
        result = reconcile(args.settlement, args.ledger, args.delimiter)
    except (InputError, OSError) as e:
        print(f"baseline failed: {e}", file=sys.stderr)
        return 2
    write_atomic(args.output, result)
    print(f"wrote {args.output} counts={json.dumps(result['counts'], sort_keys=True)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
