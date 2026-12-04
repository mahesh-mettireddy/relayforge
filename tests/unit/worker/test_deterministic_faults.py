"""Stored-data faults of a deterministic step are typed results, not endless retries (Round B, B1-03)."""

import asyncio
from uuid import uuid4

import pytest

from relayforge.infrastructure.shadow.store import ArtifactCorrupt
from relayforge.worker.activities import deterministic
from relayforge.worker.activities.deterministic import DeterministicStepExecutor
from relayforge.worker.activities.run_lifecycle import DETERMINISTIC_READS
from relayforge.worker.workflows.run import _STEP_RETRY


@pytest.mark.parametrize(
    ("fault", "code"),
    [(ArtifactCorrupt("x"), "ARTIFACT_CORRUPT"), (KeyError("text"), "STORED_INPUT_INVALID"),
     (TypeError("x"), "STORED_INPUT_INVALID")],
)
def test_a_stored_data_fault_is_a_typed_failure(monkeypatch: pytest.MonkeyPatch, fault: Exception, code: str) -> None:
    executor = DeterministicStepExecutor("dsn", None, None, None)  # type: ignore[arg-type]

    async def tx(tenant, work):  # type: ignore[no-untyped-def]
        raise fault

    monkeypatch.setattr(executor, "_tx", tx)
    monkeypatch.setattr(deterministic, "build_forge", lambda *a: None)
    result = asyncio.run(executor.execute(uuid4(), uuid4(), uuid4(), "COMPUTE"))
    assert (result.ok, result.failure_code) == (False, code)


def test_the_step_retry_is_bounded_and_the_reads_per_step_are_declared() -> None:
    assert _STEP_RETRY.maximum_attempts == 5
    assert {"ArtifactCorrupt", "KeyError"} <= set(_STEP_RETRY.non_retryable_error_types or ())
    assert DETERMINISTIC_READS == {"INPUTS": 4, "COMPUTE": 1, "COMPARE": 0}
