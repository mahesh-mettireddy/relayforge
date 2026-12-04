"""The business workflow of the demo and CI workspaces as data: three connectors, the policy, the privacy
version, the deterministic contract and the run inputs (ADR-29).

Everything here is plain JSON that the supported application commands accept (API-011, API-050..054,
API-020..023). Nothing in this module writes to a database. The journey test builds its workspace from the
same functions, so the demo and the test describe one workflow.

The baseline format is the declaration of the customer's existing process (`examples/financial-reconciliation/
baseline/baseline.py`): the mapping from its exception categories to the categories of the candidate.
"""

from collections.abc import Mapping
from typing import Any
from uuid import UUID

ROOT_NAME = "example-exports"  # logical file root, mapped to a read-only directory by RELAYFORGE_FILE_ROOTS
LEDGER_CONNECTOR = "legacy-ledger"
FILES_CONNECTOR = "settlement-exports"
COMPUTE_CONNECTOR = "platform-compute"
CONNECTOR_ROLES = ("ledger", "files", "compute")
CONNECTOR_NAMES = {"ledger": LEDGER_CONNECTOR, "files": FILES_CONNECTOR, "compute": COMPUTE_CONNECTOR}
LEDGER_SECRET = "example_pg_reader"  # noqa: S105 (the name of a secret file, not a secret)
LEDGER_ENDPOINT = {
    "host": "example-postgres", "port": 5432, "dbname": "example", "user": "example_reader",
    "sslmode": "disable",
}  # fmt: skip
BUSINESS_DATE_FILES = {
    "baseline_file": "baseline_result.json",
    "left_file": "settlement_2026-12-01.csv",
    "right_snapshot_file": "ledger_2026-12-01.csv",
}
LEDGER_SQL = (
    "SELECT trade_ref, account_id, business_date, amount, currency, revision FROM settlement_ledger_v"
    " ORDER BY trade_ref, revision, amount"
)
DIGEST_FIELDS = ["trade_ref", "account_id", "business_date", "amount", "currency", "revision"]
CATEGORY_MAP = {
    "amount_mismatch": "amount_mismatch",
    "missing_in_ledger": "missing_in_right",
    "missing_in_settlement": "missing_in_left",
    "duplicate_in_settlement": "duplicate_in_left",
    "duplicate_in_ledger": "duplicate_in_right",
}
# Scalar leaf fields of the synthetic ledger and settlement records and of the baseline output: identifiers,
# amounts, dates, categories and the fixed rule strings. Presidio reads `168400.02` as a phone number, so
# these values are reproduced exactly (ADR-29 section 6). A container name (rows, inputs, counts) is never
# declared and free-text columns are always scanned. Numbers and booleans are never scanned, so they need
# no entry. The privacy version carries the same list (`privacy_body`) and publication checks it.
EXACT_FIELDS = [
    "entry_id", "trade_ref", "account_id", "business_date", "settle_date", "amount", "currency", "revision",
    "baseline", "baseline_version", "file", "sha256", "amount_tolerance", "duplicates", "category",
    "settlement_amount", "ledger_amount", "difference",
]  # fmt: skip
BUDGETS = {
    "TOKENS": 1000, "WALL_TIME_MS": 600_000, "STEPS": 20, "MODEL_CALLS": 2, "TOOL_CALLS": 20,
    "RETRIES": 2, "OUTPUT_BYTES": 20_000_000,
}  # fmt: skip
CONTRACT_NAME = "settlement-reconciliation"
POLICY_NAME = "settlement-reconciliation-shadow-read"
PRIVACY_NAME = "settlement-reconciliation-privacy"
PROFILE_NAME = "settlement-reconciliation-model"
GEMINI_PROFILE_NAME = "settlement-reconciliation-gemini-advisory"
GEMINI_CONTRACT_NAME = "settlement-reconciliation-gemini-advisory"
GEMINI_MODEL_ID = "gemini-3.1-flash-lite"
PROMPT_NAME = "settlement-reconciliation-explanation"
PROMPT_TEXT = (
    "Explain, in two plain sentences, why the listed settlement records have no matching ledger entry. "
    "Use only the fields of the supplied comparison report. Do not state amounts that are not in the report."
)
GOAL = "reconcile the settlement file against the legacy ledger"


def connector_bodies(
    *,
    endpoint: Mapping[str, Any] = LEDGER_ENDPOINT,
    secret_ref: Mapping[str, Any] | None = None,
    root: str = ROOT_NAME,
    network_scope: str | None = None,
) -> dict[str, dict[str, Any]]:
    """`ConnectorCreate` bodies for the legacy ledger (SQL), the settlement export (FILE) and the platform
    compute capability (BUILTIN). FILE and BUILTIN revisions hold no credential (ADR-29 section 8)."""
    scope = network_scope or f"{endpoint['host']}:{endpoint['port']}"
    return {
        "ledger": {
            "name": LEDGER_CONNECTOR,
            "protocol": "SQL",
            "config": {
                "endpoint": dict(endpoint),
                "queries": [{"name": "ledger_snapshot", "sql": LEDGER_SQL, "params": {}}],
                "capability": {"key": "ledger.read_snapshot", "adapter_id": "sql.example-ledger",
                               "destination": "sql:example-ledger", "data_classification": "INTERNAL",
                               "resource_resolver": "none"},
                "validation": {"query": "ledger_snapshot", "params": {},
                               "expected_fields": ["trade_ref", "amount", "currency"]},
                "timeout_ms": 3000,
            },
            "read_secret_ref": dict(secret_ref or {"provider": "file", "ref": LEDGER_SECRET}),
            "network_scopes": [scope],
        },
        "files": {
            "name": FILES_CONNECTOR,
            "protocol": "FILE",
            "config": {
                "root": root, "allowed_suffixes": [".csv", ".psv", ".json"], "max_bytes": 1_048_576,
                "timeout_ms": 3000,
                "capability": {"key": "files.read", "adapter_id": "file.exports",
                               "destination": f"file:{root}",
                               "data_classification": "INTERNAL", "resource_resolver": "path"},
                "validation": {"path": BUSINESS_DATE_FILES["left_file"],
                               "expected_fields": ["trade_ref", "amount", "currency"]},
            },
            "read_secret_ref": {"provider": "none"},
            "network_scopes": [],
        },
        "compute": {
            "name": COMPUTE_CONNECTOR,
            "protocol": "BUILTIN",
            "config": {
                "timeout_ms": 3000,
                "capability": {"key": "compute.match_records", "adapter_id": "compute",
                               "destination": "compute:builtin", "data_classification": "CONFIDENTIAL",
                               "resource_resolver": "none"},
                "validation": {
                    "left": [{"trade_ref": "P-1", "amount": "10.10", "currency": "USD"},
                             {"trade_ref": "P-2", "amount": "5.00", "currency": "USD"}],
                    "right": [{"trade_ref": "P-1", "amount": "10.10", "currency": "USD"}],
                    "expected_fields": ["key", "category"],
                },
            },
            "read_secret_ref": {"provider": "none"},
            "network_scopes": [],
        },
    }  # fmt: skip


def step_graph(*, explain: bool = False) -> dict[str, Any]:
    """The deterministic plan of the contract (`application/shadow/plan.py` parses it again at run time)."""
    return {
        "execution_mode": "deterministic",
        "deterministic": {
            "capabilities": {"file": "files.read", "query": "ledger.read_snapshot",
                             "match": "compute.match_records"},
            "query": "ledger_snapshot",
            "baseline_format": {"category_map": dict(CATEGORY_MAP)},
            "digest_fields": list(DIGEST_FIELDS),
            "key_field": "trade_ref", "amount_field": "amount", "currency_field": "currency",
            "tolerance": "0", "max_rows": 1000, "explain": explain,
            "exact_fields": list(EXACT_FIELDS),
        },
    }  # fmt: skip


def policy_rules(capabilities: Mapping[str, UUID | str]) -> list[dict[str, Any]]:
    """ALLOW rules for the three READ capabilities in shadow mode. No rule names a WRITE effect."""

    def allow(rule_id: str, role: str, destination: str, data_class: str) -> dict[str, Any]:
        return {
            "rule_id": rule_id,
            "effect": "ALLOW",
            "capabilities": [str(capabilities[role])],
            "destinations": [destination],
            "data_classes": [data_class],
            "modes": ["shadow"],
            "effects": ["READ"],
        }

    return [
        allow("allow-ledger-read", "ledger", "sql:example-ledger", "INTERNAL"),
        allow("allow-file-read", "files", f"file:{ROOT_NAME}", "INTERNAL"),
        allow("allow-compute", "compute", "compute:builtin", "CONFIDENTIAL"),
    ]


def privacy_body() -> dict[str, Any]:
    # Imported here: scripts/ci/provision_ci_identity.py loads this file on a host python without the backend
    # package, and the host needs run_body only. Keep module-level imports standard library only.
    from relayforge.application.shadow.plan import exact_field_rules  # noqa: PLC0415

    return {
        "name": PRIVACY_NAME,
        "classification_rules": [
            {"rule_id": "ledger-exact", "entity_type": "settlement_record", "data_class": "INTERNAL",
             "handling": "ALLOW"},
            *exact_field_rules(EXACT_FIELDS, "INTERNAL"),
        ],
        "recognizer_config": {"entities": ["EMAIL_ADDRESS", "PHONE_NUMBER", "CREDIT_CARD", "IBAN_CODE"],
                              "min_score": "0.5", "custom_recognizers": []},
        "destination_allowlist": [
            {"destination": "sql:example-ledger", "max_data_class": "INTERNAL"},
            {"destination": f"file:{ROOT_NAME}", "max_data_class": "INTERNAL"},
            {"destination": "compute:builtin", "max_data_class": "CONFIDENTIAL"},
        ],
    }  # fmt: skip


def model_profile_body(*, gemini: bool = False) -> dict[str, Any]:
    """Select recorded provider metadata. Credentials belong to the gateway deployment."""
    return {
        "name": GEMINI_PROFILE_NAME if gemini else PROFILE_NAME,
        "provider": "google" if gemini else "anthropic",
        "model_id": GEMINI_MODEL_ID if gemini else "unconfigured",
        "capabilities": {"structured_output": True},
        "context_limit_tokens": 4096 if gemini else 8000, "max_output_tokens": 512 if gemini else 1000,
        "tokenizer_strategy": "approx", "allowed_destination_class": "INTERNAL",
        "secret_ref": {"provider": "env", "ref": "RELAYFORGE_MODEL_API_KEY"},
    }  # fmt: skip


def contract_draft(
    capability_ids: list[UUID | str],
    *,
    prompt: UUID | str,
    profile: UUID | str,
    policy: UUID | str,
    privacy: UUID | str,
    gemini: bool = False,
) -> dict[str, Any]:
    """`ContractDraft` of the settlement reconciliation."""
    budgets = dict(BUDGETS)
    if gemini:
        budgets.update(TOKENS=4096, MODEL_CALLS=1)
    return {
        "input_schema": {
            "type": "object", "required": list(BUSINESS_DATE_FILES), "additionalProperties": False,
            "properties": {k: {"type": "string", "maxLength": 255} for k in BUSINESS_DATE_FILES},
        },
        "output_schema": {"type": "object"}, "business_assertions": {}, "budgets": budgets,
        "default_mode": "shadow", "approval_policy": {}, "evaluation_requirements": {},
        "step_graph": step_graph(explain=gemini), "capability_ids": [str(c) for c in capability_ids],
        "prompt_version_id": str(prompt), "model_profile_id": str(profile), "policy_version_id": str(policy),
        "privacy_version_id": str(privacy),
    }  # fmt: skip


def run_body(contract_revision: UUID | str, inputs: Mapping[str, str] | None = None) -> dict[str, Any]:
    """`RunCreate` of one shadow run over the business-date files."""
    return {
        "contract_revision": str(contract_revision),
        "mode": "shadow",
        "goal": GOAL,
        "inputs": dict(inputs or BUSINESS_DATE_FILES),
    }
