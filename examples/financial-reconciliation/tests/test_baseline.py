import json
import subprocess
import sys
from pathlib import Path

import pytest

import generate
from baseline.baseline import InputError, reconcile
from conftest import DATA_DIR, ROOT

SETTLEMENT = DATA_DIR / "settlement_2026-12-01.csv"
PSV = DATA_DIR / "settlement_2026-12-01.psv"
LEDGER = DATA_DIR / "ledger_2026-12-01.csv"
SCRIPT = ROOT / "baseline" / "baseline.py"


def by_category(result: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for e in result["exceptions"]:
        out.setdefault(e["category"], []).append(e["trade_ref"])
    return {k: sorted(v) for k, v in out.items()}


def test_baseline_finds_the_planted_discrepancies_it_is_able_to_see() -> None:
    planted = generate.build().planted
    result = reconcile(SETTLEMENT, LEDGER)
    found = by_category(result)
    for category in ("amount_mismatch", "missing_in_ledger", "missing_in_settlement",
                     "duplicate_in_settlement", "duplicate_in_ledger"):
        assert found[category] == sorted(planted[category]), category
    assert set(found) == {"amount_mismatch", "missing_in_ledger", "missing_in_settlement",
                          "duplicate_in_settlement", "duplicate_in_ledger"}


def test_baseline_does_not_check_currency_so_currency_mismatches_look_matched() -> None:
    planted = generate.build().planted
    result = reconcile(SETTLEMENT, LEDGER)
    assert result["rules"]["currency_checked"] is False
    exception_refs = {e["trade_ref"] for e in result["exceptions"]}
    assert not set(planted["currency_mismatch"]) & exception_refs


def test_counts_are_consistent_with_the_input_rows() -> None:
    result = reconcile(SETTLEMENT, LEDGER)
    c = result["counts"]
    settlement_keys = result["inputs"]["settlement"]["rows"] - c["duplicate_in_settlement"]
    # Every distinct settlement key is matched, mismatched, missing from the ledger or a duplicate on either side.
    accounted = (c["matched"] + c["amount_mismatch"] + c["missing_in_ledger"] + c["duplicate_in_ledger"]
                 + c["duplicate_in_settlement"])
    assert accounted == settlement_keys
    assert c["amount_mismatch"] == generate.PLANT_COUNTS["amount_mismatch"]


def test_amount_difference_is_exact_decimal() -> None:
    planted = generate.build().planted
    first = next(e for e in reconcile(SETTLEMENT, LEDGER)["exceptions"] if e["trade_ref"] == planted["amount_mismatch"][0])
    assert first["difference"] == "0.01"
    assert first["settlement_amount"] != first["ledger_amount"]


def test_pipe_delimited_file_gives_the_same_exceptions() -> None:
    csv_result, psv_result = reconcile(SETTLEMENT, LEDGER), reconcile(PSV, LEDGER)
    assert csv_result["exceptions"] == psv_result["exceptions"]
    assert csv_result["inputs"]["settlement"]["sha256"] != psv_result["inputs"]["settlement"]["sha256"]


def test_cli_output_is_byte_identical_across_runs(tmp_path: Path) -> None:
    outs = []
    for n in (1, 2):
        out = tmp_path / f"run{n}" / "baseline_result.json"
        done = subprocess.run(  # noqa: S603
            [sys.executable, str(SCRIPT), "--settlement", str(SETTLEMENT), "--ledger", str(LEDGER), "--output", str(out)],
            capture_output=True, text=True, check=True)
        assert "counts=" in done.stdout
        outs.append(out.read_bytes())
        # The worker container reads this file under another uid: 0600 (the mkstemp default) made it unreadable.
        assert out.stat().st_mode & 0o777 == 0o644
    assert outs[0] == outs[1]
    data = json.loads(outs[0])
    assert data["synthetic"] is True
    assert len(data["inputs"]["ledger"]["sha256"]) == 64


@pytest.mark.parametrize(
    ("settlement_text", "message"),
    [
        ("trade_ref,account_id,settle_date,amount,currency\nA,c,2026-12-01,12x,USD\n", "invalid amount"),
        ("trade_ref,account_id,settle_date,amount,currency\nA,c,2026-12-01,NaN,USD\n", "invalid amount"),
        ("trade_ref,account_id,settle_date,amount\nA,c,2026-12-01,1.00\n", "missing columns"),
        ("trade_ref,account_id,settle_date,amount,currency\nA,c,2026-12-01,1.00\n", "wrong number of fields"),
        ("trade_ref,account_id,settle_date,amount,currency\nA,c,2026-12-01,1.00,USD,extra\n", "wrong number of fields"),
        ("trade_ref,account_id,settle_date,amount,currency\nA,c,2026-12-01,1.00,USD\nB,c,2026-12-02,1.00,USD\n", "settle_date"),
        ("trade_ref,account_id,settle_date,amount,currency\n,c,2026-12-01,1.00,USD\n", "empty trade_ref"),
    ],
)
def test_malformed_input_fails_instead_of_guessing(tmp_path: Path, settlement_text: str, message: str) -> None:
    bad = tmp_path / "bad.csv"
    bad.write_text(settlement_text)
    with pytest.raises(InputError, match=message):
        reconcile(bad, LEDGER)


def test_cli_returns_2_and_writes_nothing_on_bad_input(tmp_path: Path) -> None:
    bad = tmp_path / "bad.csv"
    bad.write_bytes(b"\xff\xfe\x00 not utf-8")
    out = tmp_path / "out.json"
    done = subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT), "--settlement", str(bad), "--ledger", str(LEDGER), "--output", str(out)],
        capture_output=True, text=True)
    assert done.returncode == 2
    assert "baseline failed" in done.stderr
    assert not out.exists()
