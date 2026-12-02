"""Deterministic generator for the synthetic settlement reconciliation example data.

All identifiers (`SYN-T-*`, `SYN-CUST-*`) and all amounts are generated here from a fixed seed. Nothing
comes from a real customer, employer or client system. The same seed always produces byte-identical files.

Usage (from this directory):
    python generate.py           # rewrite the generated files
    python generate.py --check   # exit 1 if a committed generated file differs from the generator output

The generator plants known discrepancies. It returns them in `Dataset.planted` for the example's own tests.
They are NOT the expected outcomes of the RelayForge evaluation datasets. Those are authored independently
under `evals/` (D-A13) and are never derived from this generator, the baseline script or `compute.*`.
"""
from __future__ import annotations

import argparse
import csv
import io
import random
import sys
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SEED = 20261201
BUSINESS_DATE = "2026-12-01"
TRADE_COUNT = 200
CUSTOMER_COUNT = 40
CURRENCIES = ("USD", "USD", "USD", "USD", "EUR", "GBP")
CENT = Decimal("0.01")

SETTLEMENT_COLUMNS = ("trade_ref", "account_id", "settle_date", "amount", "currency")
LEDGER_COLUMNS = ("entry_id", "trade_ref", "account_id", "business_date", "amount", "currency", "revision")

# Planted discrepancy counts per category. Categories use disjoint trades.
PLANT_COUNTS = {
    "amount_mismatch": 5,
    "currency_mismatch": 3,
    "missing_in_ledger": 4,
    "missing_in_settlement": 4,
    "duplicate_in_settlement": 3,
    "duplicate_in_ledger": 1,
}

REFERENCE_RATES = (
    ("EUR", "USD", "1.0842"),
    ("GBP", "USD", "1.2715"),
    ("USD", "EUR", "0.9223"),
    ("USD", "GBP", "0.7865"),
    ("EUR", "GBP", "0.8527"),
    ("GBP", "EUR", "1.1727"),
)
RATE_DATES = ("2026-11-30", BUSINESS_DATE)


@dataclass
class Row:
    trade_ref: str
    account_id: str
    amount: Decimal
    currency: str
    revision: int = 1


@dataclass
class Dataset:
    settlement: list[Row]
    ledger: list[Row]
    planted: dict[str, list[str]] = field(default_factory=dict)


def build() -> Dataset:
    rng = random.Random(SEED)  # noqa: S311 (synthetic data, not a security use)
    base: list[Row] = []
    for i in range(1, TRADE_COUNT + 1):
        cents = rng.randint(10_000, 25_000_000)
        base.append(
            Row(
                trade_ref=f"SYN-T-{i:06d}",
                account_id=f"SYN-CUST-{rng.randint(1, CUSTOMER_COUNT):04d}",
                amount=Decimal(cents) * CENT,
                currency=rng.choice(CURRENCIES),
            )
        )
    settlement = [Row(r.trade_ref, r.account_id, r.amount, r.currency) for r in base]
    ledger = [Row(r.trade_ref, r.account_id, r.amount, r.currency) for r in base]

    picks = rng.sample(range(TRADE_COUNT), sum(PLANT_COUNTS.values()))
    planted: dict[str, list[str]] = {}
    at = 0
    for category, count in PLANT_COUNTS.items():
        planted[category] = [base[i].trade_ref for i in picks[at : at + count]]
        at += count
    index = {r.trade_ref: n for n, r in enumerate(base)}

    for n, ref in enumerate(planted["amount_mismatch"]):
        row = settlement[index[ref]]
        # First case is a one cent difference, the others are larger. The first ledger entry is at revision 7
        # so that the demonstration can revise it to 8 (PRD step 9).
        row.amount += CENT if n == 0 else Decimal(rng.randint(2, 50_000)) * CENT
        if n == 0:
            ledger[index[ref]].revision = 7
    for ref in planted["currency_mismatch"]:
        row = settlement[index[ref]]
        row.currency = "GBP" if row.currency != "GBP" else "EUR"

    drop_ledger = set(planted["missing_in_ledger"])
    drop_settlement = set(planted["missing_in_settlement"])
    settlement = [r for r in settlement if r.trade_ref not in drop_settlement]
    ledger_out = [r for r in ledger if r.trade_ref not in drop_ledger]
    # Duplicates are appended at the end of the file or table, as a repeated delivery would be.
    for ref in planted["duplicate_in_settlement"]:
        settlement.append(_copy(settlement[_find(settlement, ref)]))
    for ref in planted["duplicate_in_ledger"]:
        ledger_out.append(_copy(ledger_out[_find(ledger_out, ref)]))
    return Dataset(settlement, ledger_out, planted)


def _copy(r: Row) -> Row:
    return Row(r.trade_ref, r.account_id, r.amount, r.currency, r.revision)


def _find(rows: list[Row], ref: str) -> int:
    return next(n for n, r in enumerate(rows) if r.trade_ref == ref)


def settlement_text(ds: Dataset, delimiter: str) -> str:
    out = io.StringIO()
    w = csv.writer(out, delimiter=delimiter, lineterminator="\n")
    w.writerow(SETTLEMENT_COLUMNS)
    for r in ds.settlement:
        w.writerow((r.trade_ref, r.account_id, BUSINESS_DATE, f"{r.amount:.2f}", r.currency))
    return out.getvalue()


def ledger_text(ds: Dataset) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(LEDGER_COLUMNS)
    for n, r in enumerate(ds.ledger, start=1):
        w.writerow((n, r.trade_ref, r.account_id, BUSINESS_DATE, f"{r.amount:.2f}", r.currency, r.revision))
    return out.getvalue()


def seed_sql(ds: Dataset) -> str:
    lines = [
        "-- Synthetic data only. Generated by examples/financial-reconciliation/generate.py. Do not edit.",
        "-- Same rows as data/ledger_" + BUSINESS_DATE + ".csv (the frozen snapshot read by the baseline).",
        "INSERT INTO ledger_entries"
        " (entry_id, trade_ref, account_id, business_date, amount, currency, revision) VALUES",
    ]
    values = [
        f"  ({n}, '{r.trade_ref}', '{r.account_id}', '{BUSINESS_DATE}', {r.amount:.2f}, '{r.currency}',"
        f" {r.revision})"
        for n, r in enumerate(ds.ledger, start=1)
    ]
    lines.append(",\n".join(values) + ";")
    lines.append(f"SELECT setval(pg_get_serial_sequence('ledger_entries', 'entry_id'), {len(ds.ledger)});")
    return "\n".join(lines) + "\n"


def rates_text() -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(("base", "quote", "rate_date", "rate"))
    for d in RATE_DATES:
        for base, quote, rate in REFERENCE_RATES:
            w.writerow((base, quote, d, rate))
    return out.getvalue()


def outputs(ds: Dataset) -> dict[Path, str]:
    return {
        ROOT / "data" / f"settlement_{BUSINESS_DATE}.csv": settlement_text(ds, ","),
        ROOT / "data" / f"settlement_{BUSINESS_DATE}.psv": settlement_text(ds, "|"),
        ROOT / "data" / f"ledger_{BUSINESS_DATE}.csv": ledger_text(ds),
        ROOT / "data" / "reference_rates.csv": rates_text(),
        ROOT / "db" / "seed.sql": seed_sql(ds),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="verify committed files instead of writing")
    args = ap.parse_args(argv)
    files = outputs(build())
    if args.check:
        stale = [str(p.relative_to(ROOT)) for p, text in files.items()
                 if not p.exists() or p.read_text(encoding="utf-8") != text]
        if stale:
            print("stale generated files: " + ", ".join(stale), file=sys.stderr)
            return 1
        print("generated files are up to date")
        return 0
    for p, text in files.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {p.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
