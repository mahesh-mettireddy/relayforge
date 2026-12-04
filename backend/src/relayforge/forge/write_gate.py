"""The write-capability registration gate (ADR-22, TASK-41).

The write capability is not registered in any deployment until the acceptance tests T09, T12, T13, T14, T16,
T17 and T22 are VERIFIED. This module is the code-level check. It reads `docs/evidence/status_overrides.csv`
(columns `ID,status,evidence`) and opens only when every required test has a row whose status is VERIFIED and
whose evidence names the run, the commit, the job and the test (below).

Evidence is `run-url|commit-sha|job|tests` (the traceability convention). The URL, a full 40 character commit
SHA, a job name and a test list that names the row's own test are all required (B2-08). This module checks the
shape and the internal consistency of a self-asserted file. It cannot show that the run exists, succeeded, ran
on that commit or ran those tests, because it reads a file and makes no network call. Until CI publishes an
attested record of each run that the worker reads instead, the gate must be treated as closed for every real
deployment, and no composition root binds a write adapter (`entrypoints/worker.py`).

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
COMMIT_SHA = re.compile(r"[0-9a-f]{40}")
JOB_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _./()-]{0,99}")
TEST_ID = re.compile(r"T[0-9]{2}")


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


def _evidence_problem(test: str, evidence: str) -> str | None:
    """Why `evidence` does not support `test`, or None. The fields are `run-url|commit-sha|job|tests`."""
    parts = [part.strip() for part in evidence.split("|")]
    if not RUN_URL.fullmatch(parts[0]):
        return "VERIFIED without a GitHub Actions run URL"
    if len(parts) != 4:
        return "VERIFIED without run-url|commit-sha|job|tests evidence"
    _, commit, job, tests = parts
    if not COMMIT_SHA.fullmatch(commit):
        return "evidence has no full 40 character lowercase commit SHA"
    if not JOB_NAME.fullmatch(job):
        return "evidence has no job name"
    listed = [t.strip() for t in tests.split(",")]
    if not listed or not all(TEST_ID.fullmatch(t) for t in listed) or test not in listed:
        return f"evidence does not list {test} among the tests the run executed"
    return None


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
        else:
            problem = _evidence_problem(test, found[0][1])
            if problem is not None:
                reasons.append(f"{test}: {problem}")
            else:
                verified.append(test)
    return GateResult(not reasons, tuple(verified), tuple(reasons))


def require_open(evidence_file: Path | str | None) -> GateResult:
    """Raises WriteGateClosed unless every required test is VERIFIED with a run URL."""
    result = check_write_gate(evidence_file)
    if not result.is_open:
        raise WriteGateClosed(result.reasons)
    return result
