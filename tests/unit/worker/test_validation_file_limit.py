"""The FILE row_limit check observes the declared byte limit of the real adapter (Round B, B1-08)."""

import asyncio
from pathlib import Path
from uuid import uuid4

import pytest

from relayforge.application.connectors.validation import (
    CapabilityRow,
    CheckFailed,
    CheckNotRun,
    RevisionSnapshot,
)
from relayforge.application.ports.types import FilterRequest, FilterResult
from relayforge.domain.ids import TenantContext, TenantId
from relayforge.worker.activities.shadow_adapters import FileRoots
from relayforge.worker.activities.validation_local import FILE_MAX_BYTES_CEILING, LocalValidationTarget


class Pass:
    async def filter(self, ctx: TenantContext, request: FilterRequest) -> FilterResult:
        return FilterResult(True, dict(request.payload), {})


def target(tmp_path: Path, **manifest: object) -> LocalValidationTarget:
    (tmp_path / "a.csv").write_text("trade_ref,amount\nT-1,1.00\n")
    body = {
        "root": "r", "allowed_suffixes": [".csv"], "timeout_ms": 3000,
        "capability": {"key": "files.read", "adapter_id": "file.exports", "destination": "file:r",
                       "data_classification": "INTERNAL", "resource_resolver": "path"},
        "validation": {"path": "a.csv", "expected_fields": ["trade_ref"]}, **manifest,
    }  # fmt: skip
    rev = RevisionSnapshot(
        TenantId(uuid4()), uuid4(), uuid4(), uuid4(), uuid4(), "FILE", "DRAFT", body, b"h", {"provider": "none"},
        None, [CapabilityRow(uuid4(), "files.read", 1, "READ", "READ")],
    )  # fmt: skip
    return LocalValidationTarget(rev, None, Pass(), FileRoots({"r": tmp_path}))  # type: ignore[arg-type]


def test_a_declared_limit_within_the_ceiling_passes_against_the_real_adapter(tmp_path: Path) -> None:
    detail = asyncio.run(target(tmp_path, max_bytes=4096).row_limit())
    assert "4096" in detail


def test_a_limit_above_the_ceiling_fails(tmp_path: Path) -> None:
    with pytest.raises(CheckFailed):
        asyncio.run(target(tmp_path, max_bytes=FILE_MAX_BYTES_CEILING + 1).row_limit())
    with pytest.raises(CheckFailed):
        asyncio.run(target(tmp_path, max_bytes=0).row_limit())


def test_a_manifest_without_a_limit_is_not_run(tmp_path: Path) -> None:
    with pytest.raises(CheckNotRun):
        asyncio.run(target(tmp_path).row_limit())
