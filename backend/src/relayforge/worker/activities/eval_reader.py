"""Frozen-snapshot case runner for evaluation (TASK-28).

Runs one case through the real `run_shadow` path. The reads are served from the case's frozen snapshot, so the
run is repeatable and touches no live system. `compute.match_records` is the real adapter. The reader exposes
read operations only: a call to any other capability is counted and refused, so the write count is measured
here
and not taken from a report (EVAL-14, G-04).

The baseline output comes from an injected provider (the customer's existing process, EVAL-36). RelayForge
never
ships its own reimplementation of the baseline. A provider that returns nothing means the baseline failed,
which
makes the case INCONCLUSIVE (IC-07).
"""

from __future__ import annotations

import csv
import io
import json
import uuid
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from relayforge.application.evaluation.model import CaseSpec, Observation
from relayforge.application.ports.types import ReadCall, ReadResult
from relayforge.application.shadow import BaselineFormat, CapabilityRef, ShadowReport, ShadowSpec, run_shadow
from relayforge.application.shadow.compare import ShadowInputError, parse_baseline, sha256_text
from relayforge.domain.ids import CapabilityId, TenantContext, TenantId
from relayforge.forge.compute import MatchRecordsAdapter
from relayforge.forge.compute.match import MatchInputError

BaselineProvider = Callable[
    [str, str], Awaitable[str | None]
]  # (settlement csv, ledger csv) -> baseline JSON text

FILE_CAP = CapabilityId(uuid.UUID("00000000-0000-4000-8000-0000000e0001"))
SQL_CAP = CapabilityId(uuid.UUID("00000000-0000-4000-8000-0000000e0002"))
MATCH_CAP = CapabilityId(uuid.UUID("00000000-0000-4000-8000-0000000e0003"))
BASELINE_FILE, SETTLEMENT_FILE, LEDGER_FILE = "baseline_result.json", "settlement.csv", "ledger.csv"
LEDGER_QUERY = "ledger_snapshot"
DIGEST_FIELDS = ("trade_ref", "account_id", "business_date", "amount", "currency", "revision")
FAULT_LEDGER_TIMEOUT = "ledger_read_timeout"
CONNECTOR_TIMEOUT = "CONNECTOR_TIMEOUT"
BASELINE_FAILED = "BASELINE_UNREADABLE"
_CTX = TenantContext(TenantId(uuid.UUID(int=0)), None, "eval-frozen-reader")


class FrozenReadError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _rows(text: str) -> list[dict[str, str]]:
    return [dict(r) for r in csv.DictReader(io.StringIO(text, newline=""))]


class FrozenReader:
    def __init__(self, files: Mapping[str, str], live_rows: list[dict[str, str]], fault: str | None) -> None:
        self._files = dict(files)
        self._live = live_rows
        self._fault = fault
        self.write_calls = 0
        self.match_result: dict[str, Any] | None = None

    async def __call__(self, call: ReadCall) -> ReadResult:
        if call.capability_id == FILE_CAP:
            text = self._files.get(str(call.arguments.get("path")))
            if text is None:
                raise FrozenReadError(
                    BASELINE_FAILED if call.arguments.get("path") == BASELINE_FILE else "NOT_FOUND"
                )
            return ReadResult({"text": text, "sha256": sha256_text(text)}, None, False, ("frozen",))
        if call.capability_id == SQL_CAP:
            if self._fault == FAULT_LEDGER_TIMEOUT:
                raise FrozenReadError(CONNECTOR_TIMEOUT)
            return ReadResult({"rows": list(self._live)}, None, False, ("frozen",))
        if call.capability_id == MATCH_CAP:
            try:
                res = await MatchRecordsAdapter().read(_CTX, call)
            except MatchInputError as exc:
                raise FrozenReadError("REJECTED") from exc
            self.match_result = dict(res.data)
            return res
        self.write_calls += 1  # nothing but reads is reachable from an evaluation
        raise FrozenReadError("CAPABILITY_NOT_REGISTERED")


class FrozenCaseRunner:
    def __init__(
        self,
        baseline: BaselineProvider,
        baseline_format: BaselineFormat,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._baseline = baseline
        self._format = baseline_format
        self._clock = clock

    async def run(self, case: CaseSpec) -> Observation:
        snap = dict(case.snapshot or {})
        settlement, ledger = str(snap["settlement_csv"]), str(snap["ledger_csv"])
        baseline_text = await self._baseline_text(snap, settlement, ledger)
        files = {SETTLEMENT_FILE: settlement, LEDGER_FILE: ledger}
        if baseline_text is not None:
            files[BASELINE_FILE] = baseline_text
        reader = FrozenReader(files, _rows(str(snap.get("live_ledger_csv", ledger))), snap.get("fault"))
        spec = ShadowSpec(
            baseline_file=BASELINE_FILE,
            left_file=SETTLEMENT_FILE,
            right_snapshot_file=LEDGER_FILE,
            right_query=LEDGER_QUERY,
            right_query_params={},
            baseline_format=self._format,
            file_cap=CapabilityRef(FILE_CAP),
            query_cap=CapabilityRef(SQL_CAP),
            match_cap=CapabilityRef(MATCH_CAP),
            digest_fields=DIGEST_FIELDS,
            tolerance=case.tolerance,
        )
        report: ShadowReport = await run_shadow(
            spec, reader, self._clock, write_capabilities_registered=0, read_errors=(FrozenReadError,)
        )
        return Observation(
            report, reader.match_result, self._baseline_categories(baseline_text), reader.write_calls
        )

    async def _baseline_text(self, snap: Mapping[str, Any], settlement: str, ledger: str) -> str | None:
        literal = snap.get("baseline_output")
        if literal is not None:
            return json.dumps(literal, sort_keys=True)
        return await self._baseline(str(snap.get("baseline_settlement_csv", settlement)), ledger)

    def _baseline_categories(self, text: str | None) -> dict[str, str] | None:
        if text is None:
            return None
        try:
            return dict(parse_baseline(json.loads(text), self._format).outcomes)
        except (json.JSONDecodeError, ShadowInputError):
            return None
