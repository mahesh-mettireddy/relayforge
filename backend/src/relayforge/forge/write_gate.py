"""The write-capability registration gate (ADR-22, TASK-41).

The write capability is not registered in any deployment until the acceptance tests T09, T12, T13, T14, T16,
T17 and T22 are VERIFIED. This module is the code-level check. It reads `docs/evidence/status_overrides.csv`
(columns `ID,status,evidence`) and opens only when every required test has a row whose status is VERIFIED and
whose evidence is a GitHub Actions run URL.

The required list is pinned twice: as the tuple below and as its SHA-256. Shortening or editing the list
without changing the pinned digest (and the test that reads ADR-22) fails closed, so the list cannot be
weakened by accident. A missing file, a malformed row, a duplicate row or any other status keeps the gate
closed. The checker never opens the gate on its own: a deployment must call `require_open` before it
registers a dispatch activity.
"""

from __future__ import annotations

import csv
import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

REQUIRED_TESTS: tuple[str, ...] = ("T09", "T12", "T13", "T14", "T16", "T17", "T22")
REQUIRED_TESTS_SHA256 = "7b1e17cafa39fc1d445abe6ffefa36dcf172e3086c2b6be2cae2110c8000cd2d"
EVIDENCE_COLUMNS = ("ID", "status", "evidence")
RUN_URL = re.compile(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/actions/runs/[0-9]+")


def required_digest(tests: Sequence[str] = REQUIRED_TESTS) -> str:
    return hashlib.sha256("\n".join(tests).encode("utf-8")).hexdigest()


class WriteGateClosed(RuntimeError):
    """The write capability may not be registered. `reasons` names each missing or unverified test."""

    def __init__(self, reasons: Sequence[str]) -> None:
        super().__init__("write capability gate closed: " + "; ".join(reasons))
        self.reasons = tuple(reasons)


@dataclass(frozen=True)
class GateResult:
    is_open: bool
    verified: tuple[str, ...]
    reasons: tuple[str, ...]


def _evidence_run(evidence: str) -> str | None:
    """The run URL is the first `|` separated part (the traceability convention: run|commit|job|tests)."""
    first = evidence.split("|", 1)[0].strip()
    return first if RUN_URL.fullmatch(first) else None


def check_write_gate(
    evidence_file: Path | str | None, *, required: Sequence[str] = REQUIRED_TESTS
) -> GateResult:
    """Pure check, never raises for a bad file: it reports a closed gate with the reasons."""
    if tuple(required) != REQUIRED_TESTS or required_digest(required) != REQUIRED_TESTS_SHA256:
        return GateResult(False, (), ("the required test list does not match its pinned digest",))
    if evidence_file is None or str(evidence_file) == "":
        return GateResult(False, (), ("no evidence file is configured",))
    path = Path(evidence_file)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return GateResult(False, (), (f"the evidence file {path.name} cannot be read",))
    rows: dict[str, list[tuple[str, str]]] = {}
    reader = csv.DictReader(text.splitlines())
    if tuple(reader.fieldnames or ()) != EVIDENCE_COLUMNS:
        return GateResult(False, (), ("the evidence file does not have the columns ID,status,evidence",))
    for row in reader:
        rows.setdefault((row.get("ID") or "").strip(), []).append(
            ((row.get("status") or "").strip(), (row.get("evidence") or "").strip())
        )
    reasons: list[str] = []
    verified: list[str] = []
    for test in required:
        found = rows.get(test)
        if not found:
            reasons.append(f"{test}: no evidence row")
        elif len(found) > 1:
            reasons.append(f"{test}: more than one evidence row")
        elif found[0][0] != "VERIFIED":
            reasons.append(f"{test}: status is {found[0][0] or 'empty'}, not VERIFIED")
        elif _evidence_run(found[0][1]) is None:
            reasons.append(f"{test}: VERIFIED without a GitHub Actions run URL")
        else:
            verified.append(test)
    return GateResult(not reasons, tuple(verified), tuple(reasons))


def require_open(evidence_file: Path | str | None) -> GateResult:
    """Raises WriteGateClosed unless every required test is VERIFIED with a run URL."""
    result = check_write_gate(evidence_file)
    if not result.is_open:
        raise WriteGateClosed(result.reasons)
    return result
