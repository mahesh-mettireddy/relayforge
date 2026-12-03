"""Exercise the worker's fixture boundary and Forge policy path without an external call."""
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from relayforge.application.ports.types import ReadResult
from relayforge.application.provisioning.ci_fixture import sql_manifest
from relayforge.worker.activities import sql_read_step


@pytest.mark.asyncio
async def test_fixture_reader_uses_forge_policy_and_output_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    tid, rid, sid, author, capability, connector = (uuid4() for _ in range(6))
    manifest = sql_manifest()
    rule = {
        "rule_id": "ci-reader", "effect": "ALLOW", "capabilities": [str(capability)],
        "destinations": ["example-postgres:5432"], "data_classes": ["internal"],
        "modes": ["shadow"], "effects": ["READ"],
    }
    row = (
        author, {"inputs": manifest["validation"]["params"]}, {"steps": [{"capability_ids": [str(capability)]}]},
        1, [rule], capability, 1, connector, manifest,
        {"provider": "file", "ref": "example_pg_reader"}, ["example-postgres:5432"],
    )
    reader = MagicMock()
    reader.validate_input = AsyncMock(return_value=MagicMock(ok=True))
    reader.read = AsyncMock(return_value=ReadResult({"rows": [{"amount": "47689.41"}]}, None, False, ()))
    monkeypatch.setattr(sql_read_step, "SqlReadAdapter", MagicMock(return_value=reader))
    privacy = MagicMock()
    privacy.filter = AsyncMock(return_value=MagicMock(allowed=True, sanitized={"rows": []}))
    executor = sql_read_step.CiSqlReadStepExecutor("fixture-dsn", MagicMock(), privacy)
    load = MagicMock(return_value=row)
    monkeypatch.setattr(executor, "_load", load)

    result = await executor.execute(tid, rid, sid)
    assert result.ok and result.output_bytes == len(b'{"rows": []}')
    reader.read.assert_awaited_once()
    privacy.filter.assert_awaited_once()
    assert reader.read.await_args.args[1].arguments["params"] == {"business_date": "2026-12-01"}

    reader.read.reset_mock()
    rule["effect"] = "HARD_DENY"
    assert (await executor.execute(tid, rid, sid)).failure_code == "READ_REFUSED"
    reader.read.assert_not_awaited()

    load.return_value = (row[0], {"inputs": {"business_date": "2026-11-01"}}, *row[2:])
    assert (await executor.execute(tid, rid, sid)).failure_code == "READ_BINDING_UNAVAILABLE"
    reader.read.assert_not_awaited()
