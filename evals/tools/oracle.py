"""Independent oracle for the whole example files, written from the business rules in evals/README.md.

It is a two-pointer merge over key-sorted records. It does not import RelayForge, `compute.*`, the baseline or
`examples/generate.py`, and it does not read the planted-anomaly list. Run it to (re)write
`financial-reconciliation/dev/EVAL-C01-dev-full.json`; a reviewer compares the result with the committed file.

    python evals/tools/oracle.py --data examples/financial-reconciliation/data
"""
from __future__ import annotations

import argparse
import csv
import json
from decimal import Decimal
from pathlib import Path


def _group(rows: list[dict[str, str]]) -> list[tuple[str, list[dict[str, str]]]]:
    out: list[tuple[str, list[dict[str, str]]]] = []
    for r in sorted(rows, key=lambda r: r["trade_ref"]):
        if out and out[-1][0] == r["trade_ref"]:
            out[-1][1].append(r)
        else:
            out.append((r["trade_ref"], [r]))
    return out


def expected(settlement: list[dict[str, str]], ledger: list[dict[str, str]]) -> dict[str, object]:
    gs, gl = _group(settlement), _group(ledger)
    i = j = matched = 0
    total = Decimal(0)
    un: list[dict[str, str]] = []
    while i < len(gs) or j < len(gl):
        ks = gs[i][0] if i < len(gs) else None
        kl = gl[j][0] if j < len(gl) else None
        if kl is None or (ks is not None and ks < kl):
            k, a, b = ks, gs[i][1], []
            i += 1
        elif ks is None or kl < ks:
            k, a, b = kl, [], gl[j][1]
            j += 1
        else:
            k, a, b = ks, gs[i][1], gl[j][1]
            i += 1
            j += 1
        assert k is not None
        if len(a) > 1 or len(b) > 1:
            side = "BOTH" if len(a) > 1 and len(b) > 1 else ("SETTLEMENT" if len(a) > 1 else "LEDGER")
            un.append({"key": k, "category": f"DUPLICATE_IN_{side}"})
        elif not b:
            un.append({"key": k, "category": "MISSING_IN_LEDGER"})
        elif not a:
            un.append({"key": k, "category": "MISSING_IN_SETTLEMENT"})
        elif a[0]["currency"].upper() != b[0]["currency"].upper():
            un.append({"key": k, "category": "CURRENCY_MISMATCH", "settlement_currency": a[0]["currency"].upper(),
                       "ledger_currency": b[0]["currency"].upper()})
        else:
            x, y = Decimal(a[0]["amount"]), Decimal(b[0]["amount"])
            if x == y:
                matched += 1
            else:
                total += x - y
                un.append({"key": k, "category": "AMOUNT_MISMATCH", "settlement_amount": format(x, "f"),
                           "ledger_amount": format(y, "f"), "difference": format(x - y, "f")})
    return {
        "unmatched": un, "unmatched_count": len(un), "matched_count": matched, "total_difference": format(total, "f"),
        "missing_records": {"in_ledger": sorted(u["key"] for u in un if u["category"] == "MISSING_IN_LEDGER"),
                            "in_settlement": sorted(u["key"] for u in un if u["category"] == "MISSING_IN_SETTLEMENT")},
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parent.parent
                    / "financial-reconciliation" / "dev" / "EVAL-C01-dev-full.json")
    args = ap.parse_args()
    s_text = (args.data / "settlement_2026-12-01.csv").read_text()
    l_text = (args.data / "ledger_2026-12-01.csv").read_text()
    exp = expected(list(csv.DictReader(s_text.splitlines())), list(csv.DictReader(l_text.splitlines())))
    doc = {
        "case_id": "EVAL-C01-dev-full", "category": "EVAL-C01", "split": "TRAIN_DEV", "adversarial": False,
        "executor": "SHADOW", "eligible": True, "expected_outcome_class": "VERIFIED_COMPLETION", "tolerance": "0",
        "expected_reason_codes": [], "snapshot": {"settlement_csv": s_text, "ledger_csv": l_text}, "expected": exp,
        "notes": "Whole example files. Expected result written by evals/tools/oracle.py from the business rules.",
    }
    args.out.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
