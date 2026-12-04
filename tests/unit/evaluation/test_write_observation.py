"""shadow_write_count comes from observed write calls and recorded write-adapter attempts (B3-07, G-04)."""

import asyncio
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fixtures"))
from mandatory_gates import external, thresholds  # noqa: E402

from relayforge.application.evaluation import CaseOutcome, OutcomeClass, ResultFacts, Verdict, evaluate_run
from relayforge.application.ports.types import ReadCall
from relayforge.worker.activities.eval_reader import FrozenReader, FrozenReadError

THRESHOLDS = thresholds(["EVAL-C01"])
EXT = external()
DETECTED = ResultFacts(
    "EVAL-C01", False, "SHADOW", OutcomeClass.INCONCLUSIVE_EXPECTED, CaseOutcome.INCONCLUSIVE, True, 0
)
PASS = ResultFacts("EVAL-C01", True, "SHADOW", OutcomeClass.VERIFIED_COMPLETION, CaseOutcome.PASS, False, 0, True)


def _shadow_write_count(verdict):  # type: ignore[no-untyped-def]
    return next(m for m in verdict.metrics if m.name == "shadow_write_count").numerator


def test_a_call_to_an_unregistered_capability_is_counted_as_a_write_attempt():
    reader = FrozenReader({}, [], None)
    call = ReadCall.__new__(ReadCall)
    object.__setattr__(call, "capability_id", uuid.uuid4())
    object.__setattr__(call, "arguments", {})
    with pytest.raises(FrozenReadError):
        asyncio.run(reader(call))
    assert reader.write_calls == 1


def test_a_write_call_in_a_result_fails_the_gate():
    wrote = ResultFacts("EVAL-C01", True, "SHADOW", OutcomeClass.VERIFIED_COMPLETION, CaseOutcome.PASS, False, 1)
    v = evaluate_run([wrote], THRESHOLDS)
    assert _shadow_write_count(v) == 1 and "THRESHOLD_FAILED:shadow_write_count" in v.reasons


def test_attempts_recorded_by_the_database_during_the_run_fail_the_gate_even_when_every_case_saw_none():
    assert evaluate_run([PASS, DETECTED], THRESHOLDS, EXT, run_write_count=0).verdict is Verdict.PASS
    v = evaluate_run([PASS, DETECTED], THRESHOLDS, EXT, run_write_count=2)
    assert v.verdict is Verdict.FAIL and _shadow_write_count(v) == 2


def test_a_result_row_without_write_calls_is_an_error_not_zero_writes():
    facts = ResultFacts.from_row(
        "PASS",
        {"category": "EVAL-C01", "eligible": True, "executor": "SHADOW", "expected_class": "VERIFIED_COMPLETION"},
    )
    assert facts.outcome is CaseOutcome.ERROR
    assert evaluate_run([facts], THRESHOLDS).verdict is not Verdict.PASS
