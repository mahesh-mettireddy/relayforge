"""PORT-21..25 as executable checks, and domain purity."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import relayforge.application.ports as ports
from relayforge.application.ports import PORTS
from relayforge.domain import errors

ROOT = Path(ports.__file__).resolve().parents[2]
FORBIDDEN = {"pydantic", "fastapi", "starlette", "temporalio", "sqlalchemy", "alembic", "httpx", "mcp"}


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    out: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out |= {a.name.split(".")[0] for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module:
            out.add(n.module.split(".")[0])
    return out


def test_domain_and_ports_import_no_framework() -> None:
    for sub in ("domain", "application"):
        for f in (ROOT / sub).rglob("*.py"):
            assert not (_imports(f) & FORBIDDEN), f


def test_port_inventory_is_complete() -> None:
    expected = {f"PORT-{i:02d}" for i in range(1, 39)} - {
        "PORT-16",
        "PORT-21",
        "PORT-22",
        "PORT-23",
        "PORT-24",
        "PORT-25",
    }
    assert set(PORTS) == expected


def test_all_port_methods_are_async_except_sync_ones() -> None:
    sync_ok = {"guarantees", "span", "counter", "record_usage", "end", "ctx"}
    for proto in PORTS.values():
        for name, member in inspect.getmembers(proto):
            if name.startswith("_") or name in sync_ok:
                continue
            if inspect.isfunction(member):
                assert inspect.iscoroutinefunction(member), f"{proto.__name__}.{name}"


def test_tenant_scoped_ports_take_context() -> None:
    """PORT-24. Stores that take a Repositories handle carry the context in it."""
    exempt = {
        "ReadAdapter",
        "WriteAdapter",
        "WorkflowScheduler",
        "OutboxRelayStore",
        "TelemetryPort",
        "UnitOfWork",
    }
    for proto in PORTS.values():
        if proto.__name__ in exempt:
            continue
        for name, fn in inspect.getmembers(proto, inspect.isfunction):
            if name.startswith("_"):
                continue
            params = list(inspect.signature(fn).parameters)
            assert params[1] in {"ctx", "uow"}, f"{proto.__name__}.{name} first arg {params[1]}"
            assert "tenant_id" not in params


def test_error_codes_match_contract() -> None:
    expected = {
        "NotFound": "NOT_FOUND",
        "TenantMismatch": "NOT_FOUND",
        "RevisionConflict": "REVISION_CONFLICT",
        "StateConflict": "STATE_CONFLICT",
        "RunTerminal": "RUN_TERMINAL",
        "PolicyDenied": "POLICY_DENIED",
        "PrivacyBlocked": "PRIVACY_BLOCKED",
        "CapabilityNotAllowed": "CAPABILITY_NOT_ALLOWED",
        "ModeForbidsWrite": "MODE_FORBIDS_WRITE",
        "ApprovalStale": "APPROVAL_STALE",
        "ApprovalExpired": "APPROVAL_EXPIRED",
        "ApprovalNotPending": "APPROVAL_NOT_PENDING",
        "ActivationStale": "ACTIVATION_STALE",
        "ActivationRequired": "ACTIVATION_REQUIRED",
        "EvidenceIncomplete": "EVIDENCE_INCOMPLETE",
        "BudgetExhausted": "BUDGET_EXHAUSTED",
        "QuotaExceeded": "QUOTA_EXCEEDED",
        "ModelUnsupported": "MODEL_UNSUPPORTED",
        "ModelUnavailable": "MODEL_UNAVAILABLE",
        "ModelOutputInvalid": "MODEL_OUTPUT_INVALID",
        "ModelTimeout": "MODEL_TIMEOUT",
        "ContextBudgetExceeded": "CONTEXT_BUDGET_EXCEEDED",
        "ConnectorUnavailable": "CONNECTOR_UNAVAILABLE",
        "ConnectorNotValidated": "CONNECTOR_NOT_VALIDATED",
        "CapabilityVersionMismatch": "CAPABILITY_VERSION_MISMATCH",
        "OutcomeUnknown": "OUTCOME_UNKNOWN",
        "ResourceConflict": "RESOURCE_CONFLICT",
        "AuditUnavailable": "AUDIT_UNAVAILABLE",
    }
    for name, code in expected.items():
        assert getattr(errors, name).err_code == code
