"""Shared helpers of the evaluation tests (TASK-28, TASK-37). Test code only.

The baseline provider runs the real example baseline script (`examples/financial-reconciliation/baseline`) over
the case's frozen files, as the customer's existing process would. The category map is the contract's declaration
for that baseline format.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import tempfile
from pathlib import Path

from relayforge.application.evaluation import DatasetBundle
from relayforge.application.shadow import BaselineFormat
from relayforge.infrastructure.evaluation import load_dataset_dir
from relayforge.worker.activities.eval_reader import FrozenCaseRunner

REPO = Path(__file__).resolve().parents[2]
EVALS = REPO / "evals" / "financial-reconciliation"
EXAMPLE = REPO / "examples" / "financial-reconciliation"

EXAMPLE_FORMAT = BaselineFormat(category_map={
    "amount_mismatch": "amount_mismatch",
    "missing_in_ledger": "missing_in_right",
    "missing_in_settlement": "missing_in_left",
    "duplicate_in_settlement": "duplicate_in_left",
    "duplicate_in_ledger": "duplicate_in_right",
})


async def run_example_baseline(settlement_csv: str, ledger_csv: str) -> str | None:
    """Output of the real baseline script, or None when the script fails (IC-07)."""
    return await asyncio.to_thread(_run_baseline, settlement_csv, ledger_csv)


def _run_baseline(settlement_csv: str, ledger_csv: str) -> str | None:
    with tempfile.TemporaryDirectory() as d:
        s, ledger, out = Path(d) / "s.csv", Path(d) / "l.csv", Path(d) / "out.json"
        s.write_text(settlement_csv)
        ledger.write_text(ledger_csv)
        done = subprocess.run(  # noqa: S603
            [sys.executable, str(EXAMPLE / "baseline" / "baseline.py"), "--settlement", str(s), "--ledger",
             str(ledger), "--output", str(out)], capture_output=True, text=True, check=False)
        return out.read_text() if done.returncode == 0 and out.exists() else None


def runner() -> FrozenCaseRunner:
    return FrozenCaseRunner(run_example_baseline, EXAMPLE_FORMAT)


def bundle() -> DatasetBundle:
    return load_dataset_dir(EVALS)
