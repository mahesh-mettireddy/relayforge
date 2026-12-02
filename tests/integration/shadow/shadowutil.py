"""Helpers of the shadow integration suite. Imported by name, so it cannot collide with another conftest."""

from __future__ import annotations

import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

from relayforge.application.ports.types import FilterRequest, FilterResult
from relayforge.application.shadow import BaselineFormat, CapabilityRef, ShadowSpec
from relayforge.domain.ids import CapabilityId, PrincipalId, TenantContext, TenantId
from relayforge.domain.policy import PolicyEffect, PolicyRule, PolicySet
from relayforge.domain.values import DataClassification, RunMode
from relayforge.forge.compute import DESTINATION, MatchRecordsAdapter, match_records_descriptor
from relayforge.forge.descriptors import read_descriptor
from relayforge.forge.files import FileReadAdapter
from relayforge.forge.registry import ForgeRegistry
from relayforge.forge.sql import NamedQuery, SqlReadAdapter, SqlSource
from relayforge.infrastructure.credentials import FileSecretResolver

REPO = Path(__file__).resolve().parents[3]
EXAMPLE = REPO / "examples" / "financial-reconciliation"
SETTLEMENT = "settlement_2026-12-01.csv"
LEDGER = "ledger_2026-12-01.csv"

TENANT = TenantId(uuid.uuid4())
CTX = TenantContext(TENANT, PrincipalId(uuid.uuid4()), "t03-shadow")
FILE_CAP = CapabilityId(uuid.uuid4())
SQL_CAP = CapabilityId(uuid.uuid4())
MATCH_CAP = CapabilityId(uuid.uuid4())
FILE_DEST, SQL_DEST = "file:example-exports", "sql:example-ledger"
ALL_CAPS = frozenset({FILE_CAP, SQL_CAP, MATCH_CAP})

# The mapping is the contract's declaration for the example baseline. It lives in the test, not in src.
EXAMPLE_FORMAT = BaselineFormat(category_map={
    "amount_mismatch": "amount_mismatch",
    "missing_in_ledger": "missing_in_right",
    "missing_in_settlement": "missing_in_left",
    "duplicate_in_settlement": "duplicate_in_left",
    "duplicate_in_ledger": "duplicate_in_right",
})
LEDGER_QUERY = NamedQuery(
    "ledger_snapshot",
    "SELECT trade_ref, account_id, business_date, amount, currency, revision FROM settlement_ledger_v"
    " ORDER BY trade_ref, revision, amount",
    {},
)


class PassThrough:
    """Test double of the privacy port. Counts the reads that were filtered."""

    def __init__(self) -> None:
        self.calls = 0

    async def filter(self, ctx: TenantContext, request: FilterRequest) -> FilterResult:
        self.calls += 1
        return FilterResult(True, dict(request.payload), {})


class Policies:
    def __init__(self, rules: tuple[PolicyRule, ...]) -> None:
        self.rules = rules

    async def policy_for(self, ctx: TenantContext) -> PolicySet:
        return PolicySet(ctx.tenant_id, 1, self.rules)


def allow_rules(modes: frozenset[RunMode] | None = None) -> tuple[PolicyRule, ...]:
    def rule(rid: str, cap: CapabilityId, dest: str, dc: str) -> PolicyRule:
        return PolicyRule(rid, PolicyEffect.ALLOW, frozenset({cap}), frozenset({dest}), frozenset({dc}),
                          modes=modes)

    return (
        rule("allow-file", FILE_CAP, FILE_DEST, "internal"),
        rule("allow-sql", SQL_CAP, SQL_DEST, "internal"),
        rule("allow-compute", MATCH_CAP, DESTINATION, "confidential"),
    )


@dataclass(frozen=True)
class Env:
    pg_host: str
    pg_port: int
    dbname: str
    reader: str
    reader_password: str
    admin_dsn: str
    secrets: FileSecretResolver


def run_baseline(work: Path, settlement: str = SETTLEMENT) -> Path:
    """Run the real example baseline script over the files in `work`."""
    out = work / "baseline_result.json"
    subprocess.run(  # noqa: S603
        [sys.executable, str(EXAMPLE / "baseline" / "baseline.py"), "--settlement", str(work / settlement),
         "--ledger", str(work / LEDGER), "--output", str(out)],
        check=True, capture_output=True, text=True,
    )
    return out


def build_registry(
    env: Env, work: Path, rules: tuple[PolicyRule, ...] | None = None
) -> tuple[ForgeRegistry, PassThrough]:
    privacy = PassThrough()
    reg = ForgeRegistry(Policies(allow_rules() if rules is None else rules), privacy)  # type: ignore[arg-type]
    files = FileReadAdapter(work, allowed_suffixes=(".csv", ".psv", ".json"))
    src = SqlSource(env.pg_host, env.pg_port, env.dbname, env.reader, "example-reader-password", sslmode="prefer")
    reg.register(TENANT, read_descriptor(
        adapter_id="file.exports", capability_id=FILE_CAP, capability_key="files.read",
        data_classification=DataClassification.INTERNAL, input_schema={}, output_schema={},
        egress_requirements={}, resource_resolver="path"), files, FILE_DEST)
    reg.register(TENANT, read_descriptor(
        adapter_id="sql.ledger", capability_id=SQL_CAP, capability_key="sql.ledger.read",
        data_classification=DataClassification.INTERNAL, input_schema={}, output_schema={},
        egress_requirements={}, resource_resolver="query"),
        SqlReadAdapter(src, env.secrets, [LEDGER_QUERY]), SQL_DEST)
    reg.register(TENANT, match_records_descriptor(MATCH_CAP), MatchRecordsAdapter(), DESTINATION)
    return reg, privacy


def make_spec(left_file: str = SETTLEMENT, fmt: BaselineFormat = EXAMPLE_FORMAT) -> ShadowSpec:
    ref = CapabilityRef
    return ShadowSpec(
        baseline_file="baseline_result.json", left_file=left_file, right_snapshot_file=LEDGER,
        right_query=LEDGER_QUERY.name, right_query_params={}, baseline_format=fmt,
        file_cap=ref(FILE_CAP), query_cap=ref(SQL_CAP), match_cap=ref(MATCH_CAP),
        digest_fields=("trade_ref", "account_id", "business_date", "amount", "currency", "revision"),
    )


