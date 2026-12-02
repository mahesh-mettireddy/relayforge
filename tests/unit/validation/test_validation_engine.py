"""The validation engine and the SHADOW_READY evidence rule (STM-C-03, STM-C-05) with fake targets.

Fakes are injected through the `ValidationTarget` port in test code only. The real-system behaviour is covered by
tests/integration/validation.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import pytest

from relayforge.application.connectors.validation import (
    AUTHENTICATION,
    CONNECTIVITY,
    FAILED,
    INCONCLUSIVE,
    LEAST_PRIVILEGE,
    PASSED,
    READ_ONLY_SURFACE,
    REQUIRED_CHECKS,
    SHADOW_READY_CHECKS,
    SIDE_EFFECTS,
    CheckFailed,
    CheckNotRun,
    RevisionSnapshot,
    Sample,
    run_validation,
    shadow_ready_decision,
)
from relayforge.application.ports.types import ValidationCheck, ValidationReport
from relayforge.domain.descriptor import AdapterDescriptor
from relayforge.domain.ids import CapabilityId, TenantId
from relayforge.domain.values import DataClassification
from relayforge.forge.descriptors import read_descriptor

pytestmark = pytest.mark.asyncio

ROWS = [{"id": 1, "v": "a"}, {"id": 2, "v": "b"}]


def _descriptor() -> AdapterDescriptor:
    return read_descriptor(
        adapter_id="fake", capability_id=CapabilityId(uuid.uuid4()), capability_key="fake.read",
        data_classification=DataClassification.INTERNAL, input_schema={}, output_schema={},
        egress_requirements={"host": "x"}, resource_resolver="id",
    )


def _rev(write_ref: dict[str, str] | None = None, read_ref: dict[str, str] | None = None) -> RevisionSnapshot:
    return RevisionSnapshot(
        tenant_id=TenantId(uuid.uuid4()), revision_id=uuid.uuid4(), connector_id=uuid.uuid4(),
        requested_by=uuid.uuid4(), report_id=uuid.uuid4(), protocol="SQL", lifecycle_state="VALIDATING", manifest={},
        config_hash=b"x" * 32, read_secret_ref=read_ref or {"provider": "file", "ref": "r"},
        write_secret_ref=write_ref, capabilities=[],
    )


class Fake:
    """Every method is green unless named in `fail` (CheckFailed), `skip` (CheckNotRun) or `boom` (other error)."""

    def __init__(self, fail: Sequence[str] = (), skip: Sequence[str] = (), boom: Sequence[str] = (),
                 drift_after_probe: bool = False) -> None:
        self.fail, self.skip, self.boom = set(fail), set(skip), set(boom)
        self.drift = drift_after_probe
        self.probed = False
        self.calls: list[str] = []
        self.descs = [_descriptor()]

    @property
    def descriptors(self) -> Sequence[AdapterDescriptor]:
        return self.descs

    def _step(self, name: str) -> str:
        self.calls.append(name)
        if name in self.fail:
            raise CheckFailed(f"{name} is red")
        if name in self.skip:
            raise CheckNotRun(f"{name} cannot run")
        if name in self.boom:
            raise ConnectionError("secret-looking detail that must not be copied")
        return f"{name} ok"

    async def connectivity(self) -> str:
        return self._step("connectivity")

    async def sample(self) -> Sample:
        self._step("sample")
        rows = ROWS if not (self.drift and self.probed) else ROWS[:1]
        return Sample(rows=rows, expected_fields=("id", "v"))

    async def invalid_input(self) -> str:
        return self._step("invalid_input")

    async def timeout(self) -> str:
        return self._step("timeout")

    async def row_limit(self) -> str:
        return self._step("row_limit")

    async def privacy_canary(self) -> str:
        return self._step("privacy_canary")

    async def write_probe(self) -> str:
        self.probed = True
        return self._step("write_probe")


def by_name(report: ValidationReport) -> dict[str, ValidationCheck]:
    return {c.name: c for c in report.checks}


async def test_all_green_passes_with_every_required_check_and_is_shadow_ready() -> None:
    report = await run_validation(Fake(), _rev())
    assert report.outcome == PASSED
    assert [c.name for c in report.checks] == list(REQUIRED_CHECKS)
    assert all(c.passed for c in report.checks)
    assert any(n.startswith("receipt_verification") for n in report.not_tested)
    assert shadow_ready_decision(report).ready


@pytest.mark.parametrize(
    ("method", "check"),
    [
        ("connectivity", "connectivity"), ("sample", "authentication"), ("invalid_input", "invalid_input"),
        ("timeout", "timeout"), ("row_limit", "documented_limits"), ("privacy_canary", "privacy_filtering"),
        ("write_probe", "least_privilege"),
    ],
)
async def test_a_red_check_fails_the_report_and_blocks_shadow_ready(method: str, check: str) -> None:
    report = await run_validation(Fake(fail=[method]), _rev())
    assert report.outcome == FAILED
    assert by_name(report)[check].passed is False
    assert not shadow_ready_decision(report).ready


@pytest.mark.parametrize("method", ["connectivity", "sample", "invalid_input", "timeout", "row_limit",
                                    "privacy_canary", "write_probe"])
async def test_a_check_that_cannot_run_is_inconclusive_never_passed(method: str) -> None:
    report = await run_validation(Fake(skip=[method]), _rev())
    assert report.outcome == INCONCLUSIVE
    assert len(report.checks) < len(REQUIRED_CHECKS) and report.not_tested
    assert not shadow_ready_decision(report).ready


async def test_unexpected_errors_are_not_observations_and_their_text_is_not_copied() -> None:
    report = await run_validation(Fake(boom=["timeout"]), _rev())
    assert report.outcome == INCONCLUSIVE
    joined = " ".join(report.not_tested)
    assert "ConnectionError" in joined and "secret-looking" not in joined


async def test_unreachable_target_skips_everything_that_needs_the_network() -> None:
    fake = Fake(fail=["connectivity"])
    report = await run_validation(fake, _rev())
    assert report.outcome == FAILED
    assert fake.calls == ["connectivity"]
    assert {CONNECTIVITY, READ_ONLY_SURFACE} == {c.name for c in report.checks}
    assert sum(1 for n in report.not_tested if "connectivity check did not pass" in n) == 8


async def test_state_change_after_the_write_probe_fails_side_effects() -> None:
    report = await run_validation(Fake(drift_after_probe=True), _rev())
    assert report.outcome == FAILED and by_name(report)[SIDE_EFFECTS].passed is False


async def test_a_write_probe_that_was_not_rejected_distrusts_side_effects_too() -> None:
    report = await run_validation(Fake(fail=["write_probe"]), _rev())
    assert by_name(report)[LEAST_PRIVILEGE].passed is False and by_name(report)[SIDE_EFFECTS].passed is False


async def test_same_read_and_write_reference_fails_the_surface_check() -> None:
    ref = {"provider": "file", "ref": "same"}
    report = await run_validation(Fake(), _rev(write_ref=ref, read_ref=ref))
    assert report.outcome == FAILED and by_name(report)[READ_ONLY_SURFACE].passed is False


async def test_missing_read_reference_fails_the_surface_check() -> None:
    report = await run_validation(Fake(), _rev(read_ref={"provider": "none"}))
    assert by_name(report)[READ_ONLY_SURFACE].passed is False


async def test_no_registered_capability_is_inconclusive() -> None:
    fake = Fake()
    fake.descs = []
    report = await run_validation(fake, _rev())
    assert report.outcome == INCONCLUSIVE


def _report(outcome: str, passed: dict[str, bool]) -> ValidationReport:
    return ValidationReport(outcome, [ValidationCheck(n, p) for n, p in passed.items()], [])


async def test_shadow_ready_needs_a_passed_report_and_each_evidence_check() -> None:
    ok = {n: True for n in SHADOW_READY_CHECKS}
    assert shadow_ready_decision(_report(PASSED, ok)).ready
    assert not shadow_ready_decision(_report(FAILED, ok)).ready
    assert not shadow_ready_decision(_report(INCONCLUSIVE, ok)).ready
    for name in SHADOW_READY_CHECKS:
        missing = {k: v for k, v in ok.items() if k != name}
        assert not shadow_ready_decision(_report(PASSED, missing)).ready
        assert not shadow_ready_decision(_report(PASSED, {**ok, name: False})).ready


async def test_authentication_is_part_of_the_shadow_evidence() -> None:
    assert AUTHENTICATION in SHADOW_READY_CHECKS and LEAST_PRIVILEGE in SHADOW_READY_CHECKS
