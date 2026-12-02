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
    "api_001", "api_002", "api_004", "api_005", "api_006", "api_007", "api_040", "api_041", "api_042", "api_043",
    "api_044", "api_045", "api_049", "api_020", "api_021", "api_022", "api_023", "api_024", "api_025", "api_026",
    "api_027", "api_028", "api_010", "api_011", "api_012", "api_013", "api_014", "api_015", "api_016", "api_017",
    "api_113", "api_114", "api_117",
    "api_034", "api_035", "api_036", "api_037", "api_050", "api_051", "api_052", "api_053",
    "api_060", "api_061", "api_062", "api_063", "api_064", "api_070", "api_071", "api_072",
    "api_030", "api_031", "api_032", "api_033", "api_046", "api_047", "api_048", "api_055", "api_090", "api_091", "api_092", "api_100", "api_101",
    "api_110", "api_111", "api_112", "api_115", "api_116", "api_003", "api_093", "api_080", "api_081", "api_082",
}
# Added by TASK-19 and not part of the public contract (browser login flow).
NOT_IN_CONTRACT = {("get", "/auth/login"), ("get", "/auth/callback"), ("post", "/auth/session/rotate")}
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


SCHEMA_KEYS = (
    "type", "format", "minimum", "maximum", "minLength", "maxLength", "pattern", "minItems", "maxItems",
    "uniqueItems", "maxProperties",
)


def _nullable(doc: dict[str, Any], schema: Any) -> tuple[Any, bool]:
    """Splits `X | null` (anyOf with a null branch, or a type list holding "null") into (X, True)."""
    schema = deref(doc, schema)
    if not isinstance(schema, dict):
        return schema, False
    branches = schema.get("anyOf")
    if branches:
        rest = [b for b in branches if deref(doc, b).get("type") != "null"]
        if len(rest) < len(branches):
            return (rest[0] if len(rest) == 1 else {"anyOf": rest}), True
    kind = schema.get("type")
    if isinstance(kind, list) and "null" in kind:
        rest_types = [t for t in kind if t != "null"]
        return {**schema, "type": rest_types[0] if len(rest_types) == 1 else rest_types}, True
    return schema, False


def _enum_values(doc: dict[str, Any], schema: Any) -> list[Any] | None:
    schema = deref(doc, schema)
    if "const" in schema:
        return [schema["const"]]
    if "enum" in schema:
        return list(schema["enum"])
    if "anyOf" in schema:
        parts = [_enum_values(doc, b) for b in schema["anyOf"]]
        if all(p is not None for p in parts):
            return [v for p in parts if p for v in p]
    return None


def canon(doc: dict[str, Any], schema: Any) -> Any:
    """A comparable form of a schema: refs resolved, `X | null` and enum spellings unified, prose dropped."""
    schema, null = _nullable(doc, schema)
    schema = deref(doc, schema)
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {"nullable": True} if null else {}
    values = _enum_values(doc, schema)
    if values is not None:
        out["enum"] = sorted(values, key=repr)
        return out  # the values decide the type
    for key in SCHEMA_KEYS:
        if key in schema:
            out[key] = sorted(schema[key]) if isinstance(schema[key], list) else schema[key]
    if "properties" in schema or schema.get("additionalProperties") is False:
        out["properties"] = {k: canon(doc, v) for k, v in schema.get("properties", {}).items()}
        out["required"] = sorted(schema.get("required", []))
        out["closed"] = schema.get("additionalProperties") is False
    elif isinstance(schema.get("additionalProperties"), dict):
        out["values"] = canon(doc, schema["additionalProperties"])
    if "propertyNames" in schema:
        out["propertyNames"] = canon(doc, schema["propertyNames"])
    if "items" in schema:
        out["items"] = canon(doc, schema["items"])
    for key in ("anyOf", "oneOf"):
        if key in schema:
            branches = sorted((canon(doc, b) for b in schema[key]), key=lambda b: json.dumps(b, sort_keys=True))
            out["oneOf"] = branches
    return out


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
    assert got["operationId"] == op_id
    # parameters: name, location, required flag and constraints
    assert params(generated, got) == params(CONTRACT, want)
    # request body: presence, required properties and property names of the object schema
    assert ("requestBody" in want) == ("requestBody" in got)
    if "requestBody" in want:
        wanted, served = want["requestBody"]["content"], got["requestBody"]["content"]
        assert set(served) == set(wanted), (op_id, "request media types")
        for media in wanted:
            assert canon(generated, served[media]["schema"]) == canon(CONTRACT, wanted[media]["schema"]), (
                op_id,
                "request body",
                media,
            )
        assert bool(want["requestBody"].get("required")) == bool(got["requestBody"].get("required"))
    # declared responses: the same status codes, the same success media type
    assert set(got["responses"]) == set(want["responses"]), (op_id, sorted(got["responses"]), sorted(want["responses"]))
    ok = next(c for c in want["responses"] if c.startswith("2"))
    assert set(got["responses"][ok].get("content", {})) == set(want["responses"][ok].get("content", {}))
    # the success response schema, compared in full (names, required, types, formats, enums, bounds)
    if "application/json" in want["responses"][ok].get("content", {}):
        w = want["responses"][ok]["content"]["application/json"]["schema"]
        assert "application/json" in got["responses"][ok].get("content", {}), (op_id, "no response_model")
        g = got["responses"][ok]["content"]["application/json"]["schema"]
        assert canon(generated, g) == canon(CONTRACT, w), (op_id, "response body")


def test_contract_error_envelope_is_the_one_the_api_returns() -> None:
    envelope = CONTRACT["components"]["schemas"]["ErrorEnvelope"]
    assert envelope["additionalProperties"] is False
    assert set(envelope["required"]) == {"code", "message", "request_id", "retryable"}
    from relayforge.api.problem import RETRY_AFTER_SECONDS, STATUS_FOR_CODE

    assert set(STATUS_FOR_CODE) <= set(envelope["properties"]["code"]["enum"])
    assert set(RETRY_AFTER_SECONDS) <= set(STATUS_FOR_CODE)


def test_every_served_contract_route_is_in_the_implemented_set(generated: dict[str, Any]) -> None:
    """A route that is served but not listed would escape the request and response schema comparison."""
    contract_ids = {key: op["operationId"] for key, op in operations(CONTRACT).items()}
    served = {contract_ids[key] for key in operations(generated) if key in contract_ids}
    assert served == IMPLEMENTED, sorted(served ^ IMPLEMENTED)


def test_the_schema_comparison_detects_drift() -> None:
    me = CONTRACT["components"]["schemas"]["Me"]
    assert canon(CONTRACT, me) == canon(CONTRACT, {"$ref": "#/components/schemas/Me"})
    for mutate in (
        lambda s: s["required"].remove("roles"),
        lambda s: s["properties"].pop("permissions"),
        lambda s: s["properties"]["workspace_id"].update(format="date-time"),
        lambda s: s["properties"]["roles"]["items"].update(maxLength=99),
    ):
        changed = json.loads(json.dumps(me))
        mutate(changed)
        assert canon(CONTRACT, changed) != canon(CONTRACT, me)
