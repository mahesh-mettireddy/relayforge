"""The customer's baseline process for evaluation runs (TASK-28, OI-12, EVAL-36).

RelayForge never reimplements the baseline. This provider runs the customer's own script as a subprocess
over the
case's frozen settlement and ledger files and returns its output file. Anything but a clean exit with an
output
file returns None, which the case runner records as a failed baseline (the case becomes INCONCLUSIVE, IC-07).

The script path and the category map (the contract's declaration of how the baseline names its
categories) come
from deployment configuration. When either is absent the provider raises `ConfigError` on first use instead of
guessing, so an unconfigured worker never produces an evaluation result.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

from relayforge.application.shadow import BaselineFormat
from relayforge.infrastructure.db.dsn import ConfigError

BASELINE_SCRIPT_ENV = "RELAYFORGE_EVAL_BASELINE_SCRIPT"
BASELINE_FORMAT_ENV = "RELAYFORGE_EVAL_BASELINE_FORMAT_FILE"
_TIMEOUT_SECONDS = 60.0
_MAX_OUTPUT_BYTES = 4 * 1024 * 1024


class SubprocessBaseline:
    def __init__(
        self, script: Path, *, python: str = sys.executable, timeout: float = _TIMEOUT_SECONDS
    ) -> None:
        if not script.is_file():
            raise ConfigError("the evaluation baseline script does not exist")
        self._script, self._python, self._timeout = script, python, timeout

    async def __call__(self, settlement_csv: str, ledger_csv: str) -> str | None:
        with tempfile.TemporaryDirectory() as d:
            s, ledger, out = Path(d) / "settlement.csv", Path(d) / "ledger.csv", Path(d) / "baseline.json"
            s.write_text(settlement_csv, encoding="utf-8")
            ledger.write_text(ledger_csv, encoding="utf-8")
            argv = [
                self._python,
                str(self._script),
                "--settlement",
                str(s),
                "--ledger",
                str(ledger),
                "--output",
                str(out),
            ]
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                cwd=d,
                env={"PATH": os.environ.get("PATH", "")},  # no credentials reach the customer's process
            )
            try:
                code = await asyncio.wait_for(proc.wait(), self._timeout)
            except TimeoutError:
                proc.kill()
                await proc.wait()
                return None
            if code != 0 or not out.is_file() or out.stat().st_size > _MAX_OUTPUT_BYTES:
                return None
            return out.read_text(encoding="utf-8")


class UnboundBaseline:
    """No baseline is configured: every use fails explicitly."""

    async def __call__(self, settlement_csv: str, ledger_csv: str) -> str | None:
        raise ConfigError(f"no evaluation baseline is configured ({BASELINE_SCRIPT_ENV})")


def load_baseline_format(path: Path) -> BaselineFormat:
    """`{"category_map": {...}}` plus optional field names, as declared by the contract."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError("cannot read the evaluation baseline format file") from exc
    category_map = doc.get("category_map") if isinstance(doc, dict) else None
    if (
        not isinstance(category_map, dict)
        or not category_map
        or not all(isinstance(k, str) and isinstance(v, str) for k, v in category_map.items())
    ):
        raise ConfigError("the baseline format file needs a non-empty category_map of strings")
    fields: Mapping[str, str] = {k: v for k, v in doc.items() if k != "category_map" and isinstance(v, str)}
    try:
        return BaselineFormat(category_map=dict(category_map), **fields)
    except TypeError as exc:
        raise ConfigError("the baseline format file names an unknown field") from exc
