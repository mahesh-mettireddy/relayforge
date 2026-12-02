import csv
import subprocess
import sys

import generate
from conftest import DATA_DIR, ROOT


def test_committed_files_match_generator() -> None:
    done = subprocess.run([sys.executable, str(ROOT / "generate.py"), "--check"], capture_output=True, text=True)  # noqa: S603
    assert done.returncode == 0, done.stderr


def test_generator_is_deterministic() -> None:
    a, b = generate.build(), generate.build()
    assert generate.outputs(a) == generate.outputs(b)


def test_every_planted_category_is_present_and_disjoint() -> None:
    ds = generate.build()
    assert {k: len(v) for k, v in ds.planted.items()} == generate.PLANT_COUNTS
    refs = [r for v in ds.planted.values() for r in v]
    assert len(refs) == len(set(refs))


def test_all_identifiers_are_labelled_synthetic() -> None:
    for path in (DATA_DIR / "settlement_2026-12-01.csv", DATA_DIR / "ledger_2026-12-01.csv"):
        with path.open(newline="") as f:
            for row in csv.DictReader(f):
                assert row["trade_ref"].startswith("SYN-T-")
                assert row["account_id"].startswith("SYN-CUST-")


def test_csv_and_pipe_delimited_settlement_files_hold_the_same_rows() -> None:
    def rows(name: str, delimiter: str) -> list[dict[str, str]]:
        with (DATA_DIR / name).open(newline="") as f:
            return list(csv.DictReader(f, delimiter=delimiter))

    assert rows("settlement_2026-12-01.csv", ",") == rows("settlement_2026-12-01.psv", "|")
