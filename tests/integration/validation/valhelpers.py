"""Helpers of the validation integration suite. Imported by name, so it cannot collide with another conftest."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from relayforge.application.ports.secrets import Secret
from relayforge.infrastructure.credentials import FileSecretResolver

QUERY = (
    "SELECT trade_ref, amount, business_date FROM settlement_ledger_v "
    "WHERE business_date = %(business_date)s::date ORDER BY trade_ref"
)


class SpyResolver:
    """Records every reference that is resolved, so a test can prove the write reference never is."""

    def __init__(self, inner: FileSecretResolver) -> None:
        self._inner = inner
        self.resolved: list[str] = []

    def resolve(self, ref: str) -> Secret:
        self.resolved.append(ref)
        return self._inner.resolve(ref)


def manifest_for(example: SimpleNamespace, *, user: str | None = None, port: int | None = None,
                 protocol: str = "SQL") -> dict[str, Any]:
    return {
        "protocol": protocol,
        "endpoint": {"host": example.host, "port": port or example.port, "dbname": example.dbname,
                     "user": user or example.reader, "sslmode": "prefer"},
        "capability": {"key": "ledger.read", "adapter_id": "sql.example-ledger", "destination": "sql:example-ledger",
                       "data_classification": "INTERNAL", "resource_resolver": "trade_ref"},
        "queries": [{"name": "ledger_by_date", "sql": QUERY, "params": {"business_date": "str"}}],
        "timeout_ms": 1000,
        "validation": {"query": "ledger_by_date", "params": {"business_date": "2026-12-01"},
                       "expected_fields": ["trade_ref", "amount", "business_date"]},
    }
