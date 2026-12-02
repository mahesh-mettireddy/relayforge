"""T11 (part): the routes of the running application match contracts/openapi.json for every implemented operation.

Compares what FastAPI generates from the real application with the committed contract: path, method, operation
ID, parameters (name, location, required, constraints), request body shape and the declared response status
codes. Needs no database: the application is built, never started.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from relayforge.api.stream import StreamSettings
from relayforge.entrypoints.api import ApiSettings, create_app
from relayforge.infrastructure.identity.config import IdentitySettings

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
METHODS = ("get", "post", "put", "patch", "delete")
IMPLEMENTED = {
    "api_001", "api_002", "api_004", "api_040", "api_041", "api_042", "api_043", "api_044", "api_045", "api_049",
}
# Added by TASK-19 and not part of the public contract (browser login flow).
NOT_IN_CONTRACT = {("get", "/auth/login"), ("get", "/auth/callback"), ("post", "/auth/logout"), ("post", "/auth/session/rotate")}
CONSTRAINTS = ("type", "format", "minimum", "maximum", "minLength", "maxLength", "pattern", "default", "enum")


class _Source:
    def fetch(self) -> dict[str, Any]:
        return {"keys": []}


@pytest.fixture(scope="module")
def generated() -> dict[str, Any]:
    identity = IdentitySettings(
        issuer="https://idp.test", audience="x", jwks_uri="unused", authorization_endpoint="https://a/auth",
        token_endpoint="unused", redirect_uri="https://a/cb", client_secret="s" * 16,  # noqa: S106
        signing_key=b"k" * 32, allowed_origins=frozenset({"https://a"}),
    )
    settings = ApiSettings(dsn="postgresql://unused/unused", pool_min=1, pool_max=1, pool_timeout=1.0,
                           stream=StreamSettings(), host="127.0.0.1", port=1)
    return create_app(settings, identity, jwks_source=_Source()).openapi()


def deref(doc: dict[str, Any], node: Any) -> Any:
    while isinstance(node, dict) and "$ref" in node:
        target: Any = doc
        for part in node["$ref"].lstrip("#/").split("/"):
            target = target[part]
        node = target
    return node


def schema_constraints(doc: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    """The comparable keys of a parameter schema. `X | None` is unwrapped to its non-null branch."""
    schema = deref(doc, schema)
    merged = {k: v for k, v in schema.items() if k != "anyOf"}
    for branch in schema.get("anyOf", []):
        branch = deref(doc, branch)
        if branch.get("type") != "null":
            merged = {**branch, **merged}
    return {k: merged[k] for k in CONSTRAINTS if k in merged}


def params(doc: dict[str, Any], op: dict[str, Any]) -> dict[tuple[str, str], tuple[bool, dict[str, Any]]]:
    out = {}
    for raw in op.get("parameters", []):
        p = deref(doc, raw)
        out[(p["name"], p["in"])] = (bool(p.get("required", False)), schema_constraints(doc, p.get("schema", {})))
    return out


def operations(doc: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return {(m, path): op for path, item in doc["paths"].items() for m, op in item.items() if m in METHODS}


def test_every_implemented_operation_exists_in_the_contract_and_the_app(generated: dict[str, Any]) -> None:
    contract_ids = {op["operationId"]: key for key, op in operations(CONTRACT).items()}
    app_ops = operations(generated)
    assert IMPLEMENTED <= set(contract_ids), "the implemented set names an operation the contract does not have"
    for op_id in sorted(IMPLEMENTED):
        assert contract_ids[op_id] in app_ops, f"{op_id} {contract_ids[op_id]} is not served by the application"


def test_no_route_exists_outside_the_contract(generated: dict[str, Any]) -> None:
    contract_keys = set(operations(CONTRACT))
    extra = set(operations(generated)) - contract_keys - NOT_IN_CONTRACT
    assert not extra, f"routes missing from the contract: {sorted(extra)}"


@pytest.mark.parametrize("op_id", sorted(IMPLEMENTED))
def test_operation_matches_the_contract(generated: dict[str, Any], op_id: str) -> None:
    (key,) = [k for k, op in operations(CONTRACT).items() if op["operationId"] == op_id]
    want, got = operations(CONTRACT)[key], operations(generated)[key]
    if op_id != "api_004":  # api/auth owns /v1/me and keeps its generated operation ID
        assert got["operationId"] == op_id
    # parameters: name, location, required flag and constraints
    assert params(generated, got) == params(CONTRACT, want)
    # request body: presence, required properties and property names of the object schema
    assert ("requestBody" in want) == ("requestBody" in got)
    if "requestBody" in want:
        w = deref(CONTRACT, want["requestBody"]["content"]["application/json"]["schema"])
        g = deref(generated, got["requestBody"]["content"]["application/json"]["schema"])
        assert set(g["properties"]) == set(w["properties"])
        assert set(g.get("required", [])) == set(w.get("required", []))
        assert bool(want["requestBody"].get("required")) == bool(got["requestBody"].get("required"))
    # declared responses: the same status codes, the same success media type
    assert set(got["responses"]) == set(want["responses"]), (op_id, sorted(got["responses"]), sorted(want["responses"]))
    ok = next(c for c in want["responses"] if c.startswith("2"))
    assert set(got["responses"][ok].get("content", {})) == set(want["responses"][ok].get("content", {}))


def test_contract_error_envelope_is_the_one_the_api_returns() -> None:
    envelope = CONTRACT["components"]["schemas"]["ErrorEnvelope"]
    assert envelope["additionalProperties"] is False
    assert set(envelope["required"]) == {"code", "message", "request_id", "retryable"}
    from relayforge.api.problem import RETRY_AFTER_SECONDS, STATUS_FOR_CODE

    assert set(STATUS_FOR_CODE) <= set(envelope["properties"]["code"]["enum"])
    assert set(RETRY_AFTER_SECONDS) <= set(STATUS_FOR_CODE)
