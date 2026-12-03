"""Deterministic shadow comparison (TASK-27, PRD step 3, EVALUATION_SPEC section 7).

Reads the baseline output, the settlement file, the frozen ledger snapshot and the approved SQL query through
`read` (a Forge registry call bound to the run's tenant, mode and grants), checks that both sides saw the same
snapshot, runs the candidate through `compute.match_records`, and compares. There is no model call. The
service holds no write capability and cannot reach one: it only receives a read function.

A missing, denied, truncated or altered input gives INCONCLUSIVE with a reason code, never a guessed result.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from relayforge.application.ports.types import ReadCall, ReadResult
from relayforge.application.shadow.compare import (
    BaselineView,
    ShadowInputError,
    compare,
    content_digest,
    parse_baseline,
    parse_delimited,
    sha256_text,
)
from relayforge.application.shadow.model import (
    IC_REVISION_DIFFERS,
    IC_SNAPSHOT_DIFFERS,
    IC_TIMESTAMP_MISSING,
    INPUT_ALTERED,
    INPUT_INVALID,
    INPUT_TRUNCATED,
    CapabilityRef,
    Outcome,
    ShadowReport,
    ShadowSpec,
    SnapshotCheck,
    Timing,
)

ReadFn = Callable[[ReadCall], Awaitable[ReadResult]]
Clock = Callable[[], datetime]


class _Stop(Exception):
    def __init__(self, *codes: str) -> None:
        super().__init__(",".join(codes))
        self.codes = codes


def _call(ref: CapabilityRef, arguments: dict[str, Any], max_rows: int) -> ReadCall:
    return ReadCall(ref.capability_id, ref.version, arguments, max_rows)


def _delimiter(path: str) -> str:
    return "|" if path.endswith(".psv") else ","


def match_arguments(spec: ShadowSpec, left: list[dict[str, str]], rows: list[Any]) -> dict[str, Any]:
    """The `compute.match_records` arguments of a spec. One definition for the comparison and for a step that
    computes the candidate on its own, so the two can never disagree about what was matched."""
    return {
        "left": left,
        "right": rows,
        "key_field": spec.key_field,
        "amount_field": spec.amount_field,
        "currency_field": spec.currency_field,
        "tolerance": spec.tolerance,
    }


def candidate_arguments(spec: ShadowSpec, left_text: str, rows: list[Any]) -> dict[str, Any]:
    """Parse the settlement text as `run_shadow` does and build the match arguments.

    Raises ShadowInputError for a malformed file."""
    cols = (spec.key_field, spec.amount_field, spec.currency_field)
    return match_arguments(spec, parse_delimited(left_text, _delimiter(spec.left_file), cols, "left"), rows)


async def _read_text(read: ReadFn, spec: ShadowSpec, path: str) -> tuple[str, str]:
    res = await read(_call(spec.file_cap, {"path": path}, spec.max_rows))
    text, sha = res.data.get("text"), res.data.get("sha256")
    if not isinstance(text, str) or not isinstance(sha, str):
        raise _Stop(INPUT_INVALID)
    if res.truncated:
        raise _Stop(INPUT_TRUNCATED)
    if sha256_text(text) != sha:  # a filter or transport changed the content after the adapter hashed it
        raise _Stop(INPUT_ALTERED)
    return text, sha


def _check(
    spec: ShadowSpec, base: BaselineView, left_sha: str, snap_sha: str, snap_digest: str, query_digest: str
) -> tuple[SnapshotCheck, tuple[str, ...]]:
    reasons: list[str] = []
    if base.left_sha256 != left_sha or base.right_sha256 != snap_sha:
        reasons.append(IC_SNAPSHOT_DIFFERS)
    if snap_digest != query_digest:
        reasons.append(IC_REVISION_DIFFERS)
    check = SnapshotCheck(
        base.left_sha256, base.right_sha256, left_sha, snap_sha, snap_digest, query_digest, not reasons
    )
    return check, tuple(reasons)


async def run_shadow(
    spec: ShadowSpec,
    read: ReadFn,
    clock: Clock,
    *,
    write_capabilities_registered: int | None = None,
    read_errors: tuple[type[Exception], ...] = (),
) -> ShadowReport:
    """`read_errors` are the exception types of a failed read (the Forge errors, passed in by the worker
    because this layer does not import Forge). Each has a `code`. A failed read is INCONCLUSIVE, never a
    fabricated read (EVAL-C10)."""
    started = clock()
    empty = SnapshotCheck(None, None, None, None, None, None, False)
    baseline_counts: dict[str, int] | None = None
    candidate_counts: dict[str, int] | None = None
    result_sha: str | None = None
    compared = agreed = 0
    disagreements: tuple[Any, ...] = ()
    snapshot = empty
    reasons: tuple[str, ...] = ()
    try:
        if started.tzinfo is None:
            raise _Stop(IC_TIMESTAMP_MISSING)
        fmt = spec.baseline_format
        text, _ = await _read_text(read, spec, spec.baseline_file)
        try:
            base = parse_baseline(json.loads(text), fmt)
        except json.JSONDecodeError as exc:
            raise ShadowInputError("BASELINE_UNREADABLE", "baseline output is not JSON") from exc
        cols = (spec.key_field, spec.amount_field, spec.currency_field)
        left_text, left_sha = await _read_text(read, spec, spec.left_file)
        left = parse_delimited(left_text, _delimiter(spec.left_file), cols, "left")
        snap_text, snap_sha = await _read_text(read, spec, spec.right_snapshot_file)
        snap_delim = _delimiter(spec.right_snapshot_file)
        snap_rows = parse_delimited(snap_text, snap_delim, spec.digest_fields, "snapshot")
        q = await read(_call(
            spec.query_cap,
            {"query": spec.right_query, "params": dict(spec.right_query_params)},
            spec.max_rows,
        ))
        if q.truncated:
            raise _Stop(INPUT_TRUNCATED)
        rows = q.data.get("rows")
        if not isinstance(rows, list):
            raise _Stop(INPUT_INVALID)
        digests = [
            content_digest(r, spec.digest_fields, spec.amount_field, spec.currency_field)
            for r in (snap_rows, rows)
        ]
        snapshot, reasons = _check(spec, base, left_sha, snap_sha, digests[0], digests[1])
        if reasons:
            raise _Stop(*reasons)
        match = await read(_call(spec.match_cap, match_arguments(spec, left, rows), spec.max_rows))
        compared, agreed, disagreements, baseline_counts = compare(base, match.data, fmt)
        raw_counts = match.data.get("counts")
        if isinstance(raw_counts, dict):
            candidate_counts = {k: int(v) for k, v in raw_counts.items()}
        rs = match.data.get("result_sha256")
        result_sha = rs if isinstance(rs, str) else None
        outcome = Outcome.DISAGREEMENT if disagreements else Outcome.AGREEMENT
    except _Stop as stop:
        outcome, reasons = Outcome.INCONCLUSIVE, stop.codes
    except ShadowInputError as err:
        outcome, reasons = Outcome.INCONCLUSIVE, (err.code,)
    except read_errors as err:
        outcome, reasons = Outcome.INCONCLUSIVE, (str(getattr(err, "code", "READ_FAILED")),)
    return ShadowReport(
        outcome=outcome,
        reason_codes=reasons,
        snapshot=snapshot,
        baseline_counts=baseline_counts,
        candidate_counts=candidate_counts,
        candidate_result_sha256=result_sha,
        compared_keys=compared,
        agreed_keys=agreed,
        disagreements=disagreements,
        write_capabilities_registered=write_capabilities_registered,
        timing=Timing(started, clock()),
    )
