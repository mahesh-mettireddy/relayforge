#!/usr/bin/env python3
# ruff: noqa: E501
"""TASK-05: generate the contract artifacts from docs/API_CONTRACTS.md.

Outputs (committed snapshots, JSON is valid YAML 1.2):
  contracts/openapi.json          public REST API (health and /v1), OpenAPI 3.1
  contracts/openapi-gateway.json  internal reasoning gateway API (/internal/v1), never public
  contracts/ports.json            PORT-01..PORT-38 class and method names

Usage: python scripts/gen_openapi.py [--check]
--check regenerates in memory and exits 1 when a committed snapshot differs (drift).
Standard library only. Output is deterministic: no timestamps, stable ordering.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "API_CONTRACTS.md"
OUT = ROOT / "contracts"
GENERIC_STATUS = {
    401: "Authentication failed (AUTH_REQUIRED, AUTH_INVALID, AUTH_EXPIRED, SESSION_REVOKED)",
    403: "Forbidden (CSRF_FAILED, ORIGIN_NOT_ALLOWED, FORBIDDEN)",
    404: "NOT_FOUND",
    429: "RATE_LIMITED",
    500: "INTERNAL_ERROR",
    503: "OVERLOADED or SERVICE_UNAVAILABLE",
}
Fail = SystemExit


# ---------------------------------------------------------------- markdown helpers
def split_row(line: str) -> list[str]:
    """Split a markdown table row on `|`, ignoring pipes inside backtick spans."""
    cells, cur, tick = [], [], False
    for ch in line.strip():
        if ch == "`":
            tick = not tick
        if ch == "|" and not tick:
            cells.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    cells.append("".join(cur).strip())
    return cells[1:-1] if line.strip().endswith("|") else cells[1:]


def section(text: str, start: str, end: str) -> str:
    i = text.index(start)
    j = text.index(end, i + len(start))
    return text[i:j]


def ticks(cell: str) -> list[str]:
    return re.findall(r"`([^`]*)`", cell)


def balanced(s: str, i: int) -> int:
    """Index just after the brace group opening at s[i]."""
    depth = 0
    for k in range(i, len(s)):
        if s[k] == "{":
            depth += 1
        elif s[k] == "}":
            depth -= 1
            if depth == 0:
                return k + 1
    raise Fail(f"unbalanced braces in: {s[i:i + 60]}")


def split_top(s: str, sep: str = ",") -> list[str]:
    parts, depth, cur, quote = [], 0, [], False
    for ch in s:
        if ch == '"':
            quote = not quote
        if not quote:
            if ch in "{[(<":
                depth += 1
            elif ch in "}])>":
                depth -= 1
            elif ch == sep and depth == 0:
                parts.append("".join(cur).strip())
                cur = []
                continue
        cur.append(ch)
    if "".join(cur).strip():
        parts.append("".join(cur).strip())
    return parts


def type_schema(t: str) -> dict:
    t = t.strip().rstrip(",")
    enum = re.findall(r'"([^"]+)"', t)
    if enum and re.fullmatch(r'("[^"]+"\s*\|\s*)*"[^"]+"', t):
        return {"type": "string", "enum": enum}
    if t.startswith("[") or t.endswith("[]"):
        return {"type": "array"}
    if t.startswith("{"):
        return {"type": "object"}
    return {"description": t} if t else {}


def inline_object(body: str) -> dict:
    """Parse `{ a, b?, c: type }` into an object schema. Types that are prose stay as descriptions."""
    inner = body.strip()[1:-1]
    props: dict = {}
    required: list[str] = []
    for part in split_top(inner):
        if not part or part == "...":
            continue
        name, _, typ = part.partition(":")
        name = name.strip()
        optional = name.endswith("?")
        name = name.rstrip("?")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            continue
        props[name] = type_schema(typ)
        if not optional:
            required.append(name)
    out: dict = {"type": "object", "additionalProperties": False, "properties": props}
    if required:
        out["required"] = required
    return out


# ---------------------------------------------------------------- doc extraction
def parse_errors(text: str) -> list[dict]:
    body = section(text, "### 2.2 Error code catalogue", "### 2.3")
    rows = []
    for line in body.splitlines():
        if line.startswith("| ERR-"):
            c = split_row(line)
            rows.append({"id": c[0], "code": c[1].strip("`"), "http": int(c[2]),
                         "retryable": c[3].lower(), "meaning": c[4]})
    return rows


def parse_reason_codes(text: str) -> dict[str, list[str]]:
    body = section(text, "### 2.3 Reason code catalogue", "## 3. Permissions")
    out = {}
    for line in body.splitlines():
        c = split_row(line) if line.startswith("| ") else []
        if len(c) == 2 and c[1].startswith("`"):
            out[c[0]] = ticks(c[1])
    return out


def parse_permissions(text: str) -> list[str]:
    body = section(text, "## 3. Permissions", "## 4. Shared schemas")
    perms = []
    for line in body.splitlines():
        c = split_row(line) if line.startswith("| ") else []
        if len(c) == 2:
            perms += [t for t in ticks(c[1]) if re.fullmatch(r"[a-z_]+:[a-z_]+", t)]
    return sorted(set(perms))


def parse_event_types(text: str) -> tuple[list[str], list[str]]:
    row = next(ln for ln in text.splitlines() if ln.startswith("| API-S-02"))
    cell = split_row(row)[1]
    main, _, ctrl = cell.partition("Control messages")
    return ticks(main.split("The `data`")[0]), ticks(ctrl.split("The `data`")[0])


def parse_endpoints(text: str) -> list[dict]:
    body = section(text, "## 5. Endpoints", "## 6. Event stream")
    tag = ""
    eps = []
    for line in body.splitlines():
        if line.startswith("### "):
            tag = line[4:].strip()
        if not re.match(r"\| API-\d{3}", line):
            continue
        c = split_row(line)
        m = re.fullmatch(r"(API-\d{3})( \(A\))?", c[0])
        if not m:
            raise Fail(f"bad endpoint id: {c[0]}")
        mp = re.fullmatch(r"`([A-Z]+) (/[^`]*)`", c[1])
        if not mp:
            raise Fail(f"bad method/path in {c[0]}")
        eps.append({"id": m.group(1), "added": bool(m.group(2)), "method": mp.group(1), "path": mp.group(2),
                    "permission": c[2], "request": c[3], "response": c[4], "status": c[5], "idem": c[6],
                    "audit": c[7], "tier": c[8] if len(c) > 8 else None, "tag": tag})
    by_id = {e["id"]: e for e in eps}
    for e in eps:
        m = re.match(r"same as (API-\d{3})", e["status"])
        if m:
            e["status"] = by_id[m.group(1)]["status"]
            e["response"] = by_id[m.group(1)]["response"]
    return eps


def parse_status(cell: str) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    for part in split_top(cell):
        m = re.match(r"(\d{3})", part)
        if m:
            out.setdefault(int(m.group(1)), []).extend(
                n for t in ticks(part) for n in t.split("/"))
    return out


# ---------------------------------------------------------------- schemas (section 4, 7)
def S(**kw):  # noqa: N802
    return {"type": "object", "additionalProperties": False, **kw}


def ref(n):
    return {"$ref": f"#/components/schemas/{n}"}


UUID = {"type": "string", "format": "uuid"}
TS = {"type": "string", "format": "date-time"}
DEC = {"type": "string", "pattern": r"^-?[0-9]+(\.[0-9]+)?$"}
HEX64 = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
STATE3 = {"type": "string", "enum": ["ESTIMATED", "ACTUAL", "UNKNOWN"]}
NULLABLE = lambda s: {"anyOf": [s, {"type": "null"}]}  # noqa: E731


def line_values(text: str, name: str) -> list[str]:
    m = re.search(rf'^{name}\s+((?:"[A-Z_]+"\|?)+)', text, re.M)
    if not m:
        raise Fail(f"schema line for {name} not found in doc")
    return re.findall(r'"([A-Z_]+)"', m.group(1))


def shared_schemas(text: str) -> dict:
    sec = section(text, "## 4. Shared schemas", "## 5. Endpoints")
    cmd_types = line_values(sec, "CommandType")
    kinds = re.search(r'RunBudget\s+\{ kind: ((?:"[A-Z_]+"\|?)+)', sec)
    kinds = re.findall(r'"([A-Z_]+)"', kinds.group(1))
    lld = (ROOT / "docs" / "LLD.md").read_text(encoding="utf-8")
    statuses = [s.strip() for s in re.search(r"Statuses \(17, H§7\): ([^.]+)\.", lld).group(1).split(",")]
    if len(statuses) != 17:
        raise Fail("RunStatus must have 17 values (LLD section 2)")
    link = ref("Link")
    sch = {
        "Money": S(required=["amount", "currency"], properties={
            "amount": DEC, "currency": {"type": "string", "pattern": "^[A-Z]{3}$"}}),
        "Count": S(required=["value", "state"], properties={
            "value": {"type": ["integer", "null"]}, "state": STATE3},
            description="value is null if and only if state is UNKNOWN"),
        "Usage": S(required=["input_tokens", "output_tokens", "cost", "latency_ms"], properties={
            "input_tokens": ref("Count"), "output_tokens": ref("Count"),
            "cached_tokens": ref("Count"), "reasoning_tokens": ref("Count"),
            "cost": S(required=["amount", "currency", "state"], properties={
                "amount": {"anyOf": [DEC, {"type": "null"}]},
                "currency": {"type": ["string", "null"]}, "state": STATE3}),
            "latency_ms": {"type": ["integer", "null"]}}),
        "Link": S(required=["href"], properties={"href": {"type": "string"}}),
        "ErrorFieldError": S(required=["field", "code", "message"], properties={
            "field": {"type": "string"}, "code": {"type": "string"}, "message": {"type": "string"}}),
        "RunStatus": {"type": "string", "enum": statuses},
        "RunMode": {"type": "string", "enum": ["live", "shadow", "dry_run"]},
        "RunBudget": S(required=["kind", "limit", "reserved", "consumed", "unknown_usage_charged", "currency"],
                       properties={"kind": {"type": "string", "enum": kinds}, "limit": DEC, "reserved": DEC,
                                   "consumed": DEC, "unknown_usage_charged": DEC,
                                   "currency": {"type": ["string", "null"]}}),
        "RunCreate": S(required=["contract_revision", "mode", "goal", "inputs"], properties={
            "contract_revision": UUID, "mode": ref("RunMode"),
            "goal": {"type": "string", "minLength": 1, "maxLength": 4000},
            "inputs": {"type": "object", "x-relayforge-json-document":
                       "Artifact IDs and scalar parameters. Validated against the contract revision input_schema at admission."},
            "budgets": {"type": "object", "additionalProperties": {"type": "number"}}}),
        "Run": S(required=["id", "contract_revision_id", "mode", "status", "status_reason", "pause_requested",
                           "pause_reason", "goal", "goal_revision", "current_plan_revision", "active_step_id",
                           "pending_command_count", "unresolved_effect_count", "applied_command_seq",
                           "last_event_sequence", "revision", "budgets", "created_at", "updated_at",
                           "terminal_at", "projected_at", "links"], properties={
            "id": UUID, "contract_revision_id": UUID, "mode": ref("RunMode"), "status": ref("RunStatus"),
            "status_reason": {"type": ["string", "null"]}, "pause_requested": {"type": "boolean"},
            "pause_reason": {"type": ["string", "null"]}, "goal": {"type": "string"},
            "goal_revision": {"type": "integer"}, "current_plan_revision": {"type": ["integer", "null"]},
            "active_step_id": {"anyOf": [UUID, {"type": "null"}]},
            "pending_command_count": {"type": "integer"}, "unresolved_effect_count": {"type": "integer"},
            "applied_command_seq": {"type": "integer"}, "last_event_sequence": {"type": "integer"},
            "revision": {"type": "integer"}, "budgets": {"type": "array", "items": ref("RunBudget")},
            "created_at": TS, "updated_at": TS, "terminal_at": {"anyOf": [TS, {"type": "null"}]},
            "projected_at": TS,
            "links": S(required=["self", "events", "actions", "context", "artifacts", "commands"],
                       properties={k: link for k in
                                   ["self", "events", "actions", "context", "artifacts", "commands"]})}),
        "CommandType": {"type": "string", "enum": cmd_types},
        "CommandCreate": S(required=["type", "payload"], properties={
            "type": ref("CommandType"), "expected_control_revision": {"type": "integer"},
            "payload": {"oneOf": [ref(f"CommandPayload{t.title().replace('_', '')}") for t in cmd_types]}},
            description="expected_control_revision is required except for PAUSE, CANCEL, REVOKE_CAPABILITY"),
        "CommandPayloadPause": S(properties={"reason": {"type": "string", "maxLength": 500}}),
        "CommandPayloadResume": S(),
        "CommandPayloadCancel": S(properties={"reason": {"type": "string", "maxLength": 500}}),
        "CommandPayloadReplan": S(properties={"reason": {"type": "string", "maxLength": 500}}),
        "CommandPayloadClarify": S(properties={
            "clarification_id": UUID, "answer": {"type": "string", "minLength": 1, "maxLength": 4000},
            "answer_artifact_id": UUID}, required=["clarification_id"],
            oneOf=[{"required": ["answer"]}, {"required": ["answer_artifact_id"]}]),
        "CommandPayloadReviseGoal": S(required=["expected_goal_revision", "goal"], properties={
            "expected_goal_revision": {"type": "integer"},
            "goal": {"type": "string", "minLength": 1, "maxLength": 4000}}),
        "CommandPayloadRevokeCapability": S(required=["capability_id", "reason"], properties={
            "capability_id": UUID, "reason": {"type": "string", "minLength": 1, "maxLength": 500}}),
        "CommandPayloadAdjustBudget": S(required=["kind", "new_limit"], properties={
            "kind": {"type": "string", "enum": kinds}, "new_limit": DEC, "currency": {"type": "string"}}),
        "Command": S(required=["command_id", "command_seq", "type", "state", "reject_reason_code", "created_at",
                               "delivered_at", "resolved_at", "delivery", "links"], properties={
            "command_id": UUID, "command_seq": {"type": "integer"}, "type": ref("CommandType"),
            "state": {"type": "string", "enum": ["PERSISTED", "DELIVERED", "APPLIED", "REJECTED"]},
            "reject_reason_code": {"type": ["string", "null"]}, "created_at": TS,
            "delivered_at": {"anyOf": [TS, {"type": "null"}]}, "resolved_at": {"anyOf": [TS, {"type": "null"}]},
            "delivery": {"type": "string", "enum": ["PENDING", "DELIVERED"]},
            "links": S(required=["run"], properties={"run": link})}),
        "ResourceVersion": S(required=["entity_id", "revision_no"], properties={
            "entity_id": UUID, "revision_no": {"type": "integer"}}),
        "EvidenceRef": S(required=["artifact_id", "locator", "revision"], properties={
            "artifact_id": UUID, "locator": {"type": ["string", "null"], "maxLength": 200},
            "revision": {"type": ["integer", "null"]}}),
        "PrincipalRef": S(required=["id", "display_name", "kind"], properties={
            "id": UUID, "display_name": {"type": ["string", "null"]},
            "kind": {"type": "string", "enum": ["HUMAN", "SERVICE"]}}),
        "AttemptView": S(required=["attempt_no", "state", "started_at", "finished_at", "error_code", "retryable"],
                         properties={"attempt_no": {"type": "integer"}, "state": {"type": "string"},
                                     "started_at": TS, "finished_at": {"anyOf": [TS, {"type": "null"}]},
                                     "error_code": {"type": ["string", "null"]},
                                     "retryable": {"type": ["boolean", "null"]}}),
        "ReceiptView": S(required=["external_reference", "verification_state", "verified_at", "attested"],
                         properties={"external_reference": {"type": ["string", "null"]},
                                     "verification_state": {"type": "string", "enum": [
                                         "PENDING", "VERIFIED_SUCCESS", "VERIFIED_NO_EFFECT", "DISCREPANCY",
                                         "UNKNOWN"]},
                                     "verified_at": {"anyOf": [TS, {"type": "null"}]},
                                     "attested": {"type": "boolean"}}),
        "ActionView": S(required=["id", "run_id", "step_id", "capability", "effect_class", "status",
                                  "status_reason", "resolution_basis", "risk_class", "desired_outcome",
                                  "destination", "canonical_hash", "resource_versions", "attempts", "receipt",
                                  "revision", "created_at", "updated_at"], properties={
            "id": UUID, "run_id": UUID, "step_id": UUID,
            "capability": S(required=["id", "key", "version"], properties={
                "id": UUID, "key": {"type": "string"}, "version": {"type": "integer"}}),
            "effect_class": {"type": "string", "enum": ["READ", "WRITE"]}, "status": {"type": "string"},
            "status_reason": {"type": ["string", "null"]},
            "resolution_basis": {"type": ["string", "null"], "enum": ["VERIFIED", "MANUAL_ATTESTATION", None]},
            "risk_class": {"type": "string"}, "desired_outcome": {"type": "string"},
            "destination": {"type": "string"}, "canonical_hash": HEX64,
            "resource_versions": {"type": "array", "items": ref("ResourceVersion")},
            "attempts": {"type": "array", "items": ref("AttemptView")},
            "receipt": NULLABLE(ref("ReceiptView")), "revision": {"type": "integer"},
            "created_at": TS, "updated_at": TS}),
        "ApprovalStatus": {"type": "string", "description": "Approval status values are owned by LLD STM-P"},
        "ReviewPayload": S(required=["operation", "destination", "risk_class", "material_arguments",
                                     "desired_outcome", "justification", "evidence"], properties={
            "operation": {"type": "string"}, "destination": {"type": "string"}, "risk_class": {"type": "string"},
            "material_arguments": {"type": "object", "x-relayforge-json-document":
                "Redacted but reviewable arguments of one capability, shaped by that capability's input schema."},
            "desired_outcome": {"type": "string"},
            "justification": {"type": "string"}, "evidence": {"type": "array", "items": ref("EvidenceRef")}}),
        "ApprovalView": S(required=["id", "action_id", "run_id", "status", "effective_status", "stale_reason",
                                    "action_hash", "hash_version", "review", "bound_resources",
                                    "dependency_vector_hash", "maker", "expires_at", "revision", "created_at",
                                    "decisions"], properties={
            "id": UUID, "action_id": UUID, "run_id": UUID, "status": ref("ApprovalStatus"),
            "effective_status": ref("ApprovalStatus"), "stale_reason": {"type": ["string", "null"]},
            "action_hash": HEX64, "hash_version": {"type": "integer"}, "review": ref("ReviewPayload"),
            "bound_resources": {"type": "array", "items": ref("ResourceVersion")},
            "dependency_vector_hash": HEX64, "maker": ref("PrincipalRef"), "expires_at": TS,
            "revision": {"type": "integer"}, "created_at": TS,
            "decisions": {"type": "array", "items": S(required=["decision", "actor", "reason", "at"], properties={
                "decision": {"type": "string"}, "actor": {"oneOf": [ref("PrincipalRef"), {"const": "system"}]},
                "reason": {"type": ["string", "null"]}, "at": TS})}}),
        "ApprovalDecisionRequest": S(required=["decision", "action_hash", "reason"], properties={
            "decision": {"type": "string", "enum": ["APPROVE", "REJECT"]}, "action_hash": HEX64,
            "reason": {"type": "string", "minLength": 1, "maxLength": 2000}}),
        "ApprovalRevokeRequest": S(required=["reason"], properties={
            "reason": {"type": "string", "minLength": 1, "maxLength": 2000}}),
        "ReconcileRequest": S(required=["resolution", "reason"], properties={
            "resolution": {"type": "string", "enum": ["VERIFY_NOW", "CONFIRM_SUCCESS", "CONFIRM_NO_EFFECT",
                                                      "MARK_FAILED"]},
            "reason": {"type": "string", "minLength": 1, "maxLength": 2000},
            "evidence_refs": {"type": "array", "items": ref("EvidenceRef")}},
            description="evidence_refs is required for CONFIRM_* resolutions"),
        "Reconciliation": S(required=["id", "action_id", "resolution", "resolution_basis", "state", "created_at"],
                            properties={"id": UUID, "action_id": UUID, "resolution": {"type": "string"},
                                        "resolution_basis": {"type": ["string", "null"]},
                                        "state": {"type": "string", "enum": ["PERSISTED", "DELIVERED", "APPLIED",
                                                                             "REJECTED"]},
                                        "created_at": TS}),
    }
    sch.update(resource_schemas(sch))
    return sch


def _str(lo=None, hi=None, **kw):
    s: dict = {"type": "string"}
    if lo is not None:
        s["minLength"] = lo
    if hi is not None:
        s["maxLength"] = hi
    s.update(kw)
    return s


def _int(lo=None, hi=None):
    s: dict = {"type": "integer"}
    if lo is not None:
        s["minimum"] = lo
    if hi is not None:
        s["maximum"] = hi
    return s


def _arr(items, hi=None, lo=None, unique=False):
    s: dict = {"type": "array", "items": items}
    if lo is not None:
        s["minItems"] = lo
    if hi is not None:
        s["maxItems"] = hi
    if unique:
        s["uniqueItems"] = True
    return s


def _enum(*vals):
    return {"type": "string", "enum": list(vals)}


def _obj(props: dict, optional=(), **kw):
    """Object schema. Every property is required unless listed in `optional` (the doc marks those with `?`)."""
    req = [k for k in props if k not in optional]
    return S(properties=props, **({"required": req} if req else {}), **kw)


def _map(value, keys=None, hi=200):
    names = {"enum": keys} if isinstance(keys, list) else {"pattern": "^[A-Za-z0-9._-]{1,100}$"}
    return {"type": "object", "maxProperties": hi, "propertyNames": names, "additionalProperties": value}


def resource_schemas(base: dict) -> dict:
    """Typed resource schemas of API_CONTRACTS section 4.1. Fields follow DATA_MODEL.md and the backend domain
    types. Tenant IDs, secret values and internal lease fields never appear. scripts and tests compare the
    field names with the doc notation, so a change here needs the matching change in section 4.1."""
    kinds = base["RunBudget"]["properties"]["kind"]["enum"]
    hexh = HEX64
    ident = UUID
    name = _str(1, 120)
    cls = ref("Classification")
    lifecycle = ref("ConnectorLifecycleState")
    health_s = ref("HealthState")
    ver_life = _enum("DRAFT", "APPROVED", "RETIRED")
    risk = _enum("LOW", "MEDIUM", "HIGH")
    perm = _str(3, 100, pattern="^[a-z_]+:[a-z_]+$")
    jd = ref("JsonDocument")
    n = NULLABLE
    ts, dec = TS, DEC
    secret_ref = ref("SecretRef")
    base_ver = _int(1)
    created = {"created_at": ts, "updated_at": ts}
    s: dict = {}

    s["JsonDocument"] = {
        "type": "object", "maxProperties": 200,
        "not": {"anyOf": [{"required": [k]} for k in ("value", "secret", "password", "token", "api_key")]},
        "description": "Bounded JSON object. The server validates depth, size (at most 64 KiB) and forbidden top-level keys.",
        "x-relayforge-json-document": "DATA_MODEL stores this field as a jsonb document without a fixed shape "
                                      "(JSON Schema, safe configuration, expected case result, audit data)."}
    s["JsonValue"] = {
        "type": ["string", "number", "boolean", "object", "array", "null"],
        "description": "Any JSON value inside a contract diff change.",
        "x-relayforge-json-document": "A diff change carries the value of any contract path before and after."}
    s["SecretRef"] = S(
        required=["provider"], properties={
            "provider": _str(1, 64), "ref": _str(1, 200), "version": NULLABLE(_str(None, 100))},
        description='Secret reference by name. ref is required unless provider is "none". No field can carry a value.',
        **{"if": {"properties": {"provider": {"not": {"const": "none"}}}, "required": ["provider"]},
           "then": {"required": ["ref"]}})
    s["Classification"] = _enum("PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED")
    s["EvalKind"] = _enum("OFFLINE", "SHADOW", "REGRESSION", "ADVERSARIAL", "REPLAY")
    s["ConnectorLifecycleState"] = _enum("DISCONNECTED", "REGISTERED", "VALIDATING", "VALIDATED", "FAILED",
                                         "SHADOW_READY", "REVOKED", "STALE")
    s["HealthState"] = _enum("healthy", "degraded", "unavailable", "unknown")
    s["CircuitState"] = _enum("CLOSED", "OPEN", "HALF_OPEN")
    s["ReasonRequest"] = _obj({"reason": _str(1, 2000)})

    # identity and session
    s["Me"] = _obj({"principal": ref("PrincipalRef"), "workspace_id": ident, "roles": _arr(_str(1, 100), 50),
                    "permissions": _arr(perm, 500), "release_profile": _enum("standard", "l1-shadow")},
                   optional=("release_profile",))
    s["Workspace"] = _obj({"id": ident, "slug": _str(3, 63, pattern="^[a-z0-9-]{3,63}$"),
                           "display_name": _str(None, 200)})
    s["SwitchWorkspaceRequest"] = _obj({"workspace_id": ident})
    s["HealthComponent"] = _obj({"name": _str(1, 100), "state": ref("HealthState"), "checked_at": ts})
    s["HealthDetail"] = _obj({"components": _arr(ref("HealthComponent"), 100)})

    # connectors and capabilities
    s["ConnectorHealth"] = _obj({"health_state": health_s, "circuit_state": ref("CircuitState"),
                                 "last_probe_at": n(ts), "detail_code": n(_str(None, 100))})
    scope = _str(1, 259, pattern=r"^[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?$")
    s["ConnectorRevision"] = _obj({
        "id": ident, "connector_id": ident, "revision_no": _int(1), "lifecycle_state": lifecycle,
        "config": jd, "config_hash": hexh, "manifest_hash": hexh, "adapter_fingerprint": _str(1, 200),
        "read_secret_ref": secret_ref, "write_secret_ref": n(secret_ref),
        "network_scopes": _arr(scope, 50, unique=True), "trust_state": _enum("VERIFIED", "UNVERIFIED"),
        "validated_at": n(ts), "created_by": ident, "created_at": ts, "updated_at": ts,
        "revoked_at": n(ts), "revoke_reason": n(_str(None, 2000))})
    protocol = _enum("SQL", "FILE", "REST", "MCP", "BUILTIN")
    conn = {"id": ident, "name": name, "protocol": protocol, "current_revision_id": n(ident),
            "effective_state": {"anyOf": [lifecycle, {"const": "ACTIVE"}]},
            "latest_revision": n(ref("ConnectorRevision")), "health": n(ref("ConnectorHealth")),
            "created_by": ident, "created_at": ts, "updated_at": ts, "revision": _int(1)}
    s["Connector"] = _obj(conn)
    s["ConnectorDetail"] = _obj({**conn, "revisions": _arr(ref("ConnectorRevision"), 200),
                                 "capabilities": _arr(ref("Capability"), 500),
                                 "latest_validation": n(ref("ValidationReport"))})
    s["ConnectorCreate"] = _obj({"name": name, "protocol": protocol, "config": jd, "read_secret_ref": secret_ref,
                                 "write_secret_ref": secret_ref, "network_scopes": _arr(scope, 50, unique=True)},
                                optional=("write_secret_ref",))
    s["ConnectorRevisionCreate"] = _obj({
        "config": jd, "read_secret_ref": secret_ref, "write_secret_ref": secret_ref,
        "network_scopes": _arr(scope, 50, unique=True), "base_revision_no": _int(1)}, optional=("write_secret_ref",))
    s["ConnectorValidateRequest"] = _obj({"revision_id": ident})
    s["ValidationAccepted"] = _obj({"validation_id": ident, "status_link": _str(1, 500)})
    s["ValidationCheck"] = _obj({"check_id": _str(1, 100), "outcome": _enum("PASS", "FAIL", "INCONCLUSIVE"),
                                 "critical": {"type": "boolean"}, "detail_code": n(_str(None, 100))})
    s["ValidationReport"] = _obj({
        "id": ident, "subject_type": _enum("CONNECTOR_REVISION", "CONTRACT_REVISION"), "subject_id": ident,
        "outcome": _enum("PENDING", "PASSED", "FAILED", "INCONCLUSIVE"),
        "checks": _arr(ref("ValidationCheck"), 200), "not_tested": _arr(_str(1, 200), 200), "config_hash": hexh,
        "started_at": ts, "finished_at": n(ts), "artifact_id": n(ident), "requested_by": ident})
    s["Capability"] = _obj({
        "id": ident, "connector_id": ident, "connector_revision_id": ident, "capability_key": _str(1, 200),
        "capability_version": _int(1), "descriptor_hash": hexh, "effect_class": _enum("READ", "WRITE"),
        "risk_class": risk, "idempotency_support": _enum("NONE", "KEY", "NATURAL"),
        "reconcile_support": _enum("NONE", "LOOKUP_BY_IDEMPOTENCY_KEY", "LOOKUP_BY_MARKER"),
        "external_fencing": _enum("NONE", "VERSION_PRECONDITION", "CONDITIONAL_UPDATE"),
        "absence_is_authoritative": {"type": "boolean"}, "credential_class": _enum("READ", "WRITE"),
        "verification_capability_id": n(ident),
        "verification_guarantee": _enum("INDEPENDENT_CREDENTIAL", "SAME_CREDENTIAL"),
        "freshness": _enum("SOURCE_CHECK", "NONE"), "input_schema": jd, "output_schema": jd,
        "data_classification": cls, "validation_state": lifecycle, "health_state": health_s, "created_at": ts})

    # contracts
    s["BusinessAssertion"] = _obj({
        "description": _str(1, 500), "capability_key": _str(1, 200),
        "parameters": {"type": "object", "maxProperties": 20, "additionalProperties": {
            "type": ["string", "number", "boolean"]}}}, optional=("capability_key",))
    s["ApprovalPolicy"] = _obj({"minimum_risk_class": risk, "expires_in_seconds": _int(60, 604800)},
                               optional=("minimum_risk_class", "expires_in_seconds"))
    s["EvaluationRequirements"] = _obj({"required_kinds": _arr(ref("EvalKind"), 5, unique=True),
                                        "min_cases": _int(1), "min_pass_rate": dec},
                                       optional=("required_kinds", "min_cases", "min_pass_rate"))
    s["StepNode"] = _obj({"step_key": _str(1, 100), "title": _str(1, 200), "capability_ids": _arr(ident, 50, unique=True),
                          "depends_on": _arr(_str(1, 100), 50, unique=True)})
    s["StepGraphContext"] = _obj({
        "field_allowlist": _map(_arr(_str(1, 200), 200), hi=100), "constraints": _arr(_str(1, 500), 100)},
        optional=("field_allowlist", "constraints"))
    nm = _str(1, 255)
    s["DeterministicCapabilities"] = _obj({"file": nm, "query": nm, "match": nm})
    fmt_fields = ("key_field", "exceptions_field", "category_field", "difference_field", "inputs_field",
                  "left_input", "right_input", "matched_category")
    s["DeterministicBaselineFormat"] = _obj({
        "category_map": {"type": "object", "minProperties": 1, "maxProperties": 100,
                         "additionalProperties": {"type": "string"}},
        **{f: nm for f in fmt_fields}}, optional=fmt_fields)
    det_optional = ("key_field", "amount_field", "currency_field", "tolerance", "max_rows", "explain", "exact_fields")
    s["DeterministicBlock"] = _obj({
        "capabilities": ref("DeterministicCapabilities"),
        "query": _str(pattern=r"^[A-Za-z][A-Za-z0-9_.-]{0,99}$"),
        "baseline_format": ref("DeterministicBaselineFormat"),
        "digest_fields": _arr(nm, 100, lo=1, unique=True),
        "key_field": nm, "amount_field": nm, "currency_field": nm, "tolerance": dec,
        "max_rows": _int(1, 50000), "explain": {"type": "boolean"},
        "exact_fields": _arr(nm, 100, unique=True)}, optional=det_optional)
    s["StepGraph"] = _obj({"steps": _arr(ref("StepNode"), 100), "context": ref("StepGraphContext"),
                           "execution_mode": _enum("planner", "deterministic"),
                           "deterministic": ref("DeterministicBlock")},
                          optional=("steps", "context", "execution_mode", "deterministic"))
    draft = {
        "input_schema": jd, "output_schema": jd, "business_assertions": _map(ref("BusinessAssertion")),
        "budgets": _map({"type": "number", "minimum": 0}, kinds, hi=len(kinds)), "default_mode": ref("RunMode"),
        "approval_policy": ref("ApprovalPolicy"), "evaluation_requirements": ref("EvaluationRequirements"),
        "step_graph": ref("StepGraph"), "capability_ids": _arr(ident, 200, unique=True),
        "prompt_version_id": ident, "model_profile_id": ident, "policy_version_id": ident, "privacy_version_id": ident}
    s["ContractDraft"] = _obj(draft)
    s["ContractValidationIssue"] = _obj({"path": _str(None, 500), "code": _str(None, 100),
                                         "severity": _enum("ERROR", "WARNING"), "message": _str(None, 500)})
    s["ContractValidation"] = _obj({"valid": {"type": "boolean"},
                                    "issues": _arr(ref("ContractValidationIssue"), 200)})
    state = _enum("DRAFT", "PUBLISHED")
    versions = {"prompt_version_id": ident, "model_profile_id": ident, "policy_version_id": ident,
                "privacy_version_id": ident}
    s["ContractRevision"] = _obj({
        "id": ident, "contract_id": ident, "revision_no": _int(1), "state": state, **draft,
        "content_hash": hexh, "published_at": n(ts), "published_by": n(ident),
        "validation": n(ref("ContractValidation")), **created, "revision": _int(1)})
    s["ContractRevisionSummary"] = _obj({
        "id": ident, "contract_id": ident, "revision_no": _int(1), "state": state, "content_hash": hexh,
        **versions, "published_at": n(ts), **created, "revision": _int(1)})
    s["Contract"] = _obj({"id": ident, "name": name, "latest_published_revision_id": n(ident),
                          "draft_revision_id": n(ident), "created_by": ident, **created, "revision": _int(1)})
    s["ContractCreate"] = _obj({"name": name, "draft": ref("ContractDraft")})
    s["ContractDraftCreate"] = _obj({"base_revision_id": ident}, optional=("base_revision_id",))
    s["ContractPublishRequest"] = _obj({"draft_revision_id": ident, "expected_content_hash": hexh})
    s["ContractDiffChange"] = _obj({"path": _str(1, 500), "before": ref("JsonValue"), "after": ref("JsonValue")})
    s["ContractDiff"] = _obj({"from_revision_no": _int(1), "to_revision_no": _int(1),
                              "changes": _arr(ref("ContractDiffChange"), 1000)})

    # profiles and versions
    vcommon = {"id": ident, "name": name, "version_no": _int(1), "fingerprint": hexh, "author": ident,
               "lifecycle": ver_life}
    s["ModelCapabilities"] = _obj({"structured_output": {"type": "boolean"}, "reasoning_tokens": {"type": "boolean"},
                                   "cached_tokens": {"type": "boolean"}},
                                  optional=("reasoning_tokens", "cached_tokens"))
    s["ModelCost"] = _obj({"input_per_mtok": n(dec), "output_per_mtok": n(dec),
                           "currency": n(_str(3, 3, pattern="^[A-Z]{3}$")), "state": _enum("KNOWN", "UNKNOWN")})
    s["PromptVersion"] = _obj({**vcommon, "template_ref": ident, "variables_schema": jd, "created_at": ts})
    s["PromptVersionCreate"] = _obj({"name": name, "template_ref": ident, "variables_schema": jd,
                                     "base_version_no": base_ver}, optional=("base_version_no",))
    s["ModelProfile"] = _obj({
        **vcommon, "provider": _str(1, 64), "model_id": _str(1, 200), "capabilities": ref("ModelCapabilities"),
        "region": n(_str(None, 64)), "context_limit_tokens": _int(1), "max_output_tokens": _int(1),
        "temperature": n(dec), "tokenizer_strategy": _str(1, 64), "cost": ref("ModelCost"),
        "allowed_destination_class": cls, "fallback_profile_id": n(ident), "secret_ref": secret_ref, "created_at": ts})
    s["ModelProfileCreate"] = _obj({
        "name": name, "provider": _str(1, 64), "model_id": _str(1, 200), "capabilities": ref("ModelCapabilities"),
        "region": _str(None, 64), "context_limit_tokens": _int(1), "max_output_tokens": _int(1), "temperature": dec,
        "tokenizer_strategy": _str(1, 64), "cost": ref("ModelCost"), "allowed_destination_class": cls,
        "fallback_profile_id": ident, "secret_ref": secret_ref, "base_version_no": base_ver},
        optional=("region", "temperature", "cost", "fallback_profile_id", "base_version_no"))
    sel = lambda items: _arr(items, 200, lo=1, unique=True)  # noqa: E731
    s["PolicyRule"] = _obj({
        "rule_id": _str(1, 100, pattern="^[A-Za-z0-9._:-]+$"), "effect": _enum("ALLOW", "APPROVAL", "HARD_DENY"),
        "capabilities": sel(ident), "destinations": sel(_str(1, 200)),
        "data_classes": sel(_enum("PUBLIC", "INTERNAL", "CONFIDENTIAL", "PII", "RESTRICTED")),
        "modes": sel(ref("RunMode")), "effects": sel(_enum("READ", "WRITE"))},
        optional=("capabilities", "destinations", "data_classes", "modes", "effects"),
        description="An absent selector matches anything and is allowed only on HARD_DENY. ALLOW and APPROVAL "
                    "name capabilities, destinations and data_classes (default deny).",
        **{"if": {"properties": {"effect": {"enum": ["ALLOW", "APPROVAL"]}}, "required": ["effect"]},
           "then": {"required": ["capabilities", "destinations", "data_classes"]}})
    s["Policy"] = _obj({**vcommon, "rules": _arr(ref("PolicyRule"), 500), "diff_from_version_no": n(_int(1)),
                        "diff_summary": n(_str(None, 2000)), "created_at": ts})
    s["PolicyCreate"] = _obj({"name": name, "rules": _arr(ref("PolicyRule"), 500), "base_version_no": base_ver},
                             optional=("base_version_no",))
    s["ClassificationRule"] = _obj({
        "rule_id": _str(1, 100), "entity_type": _str(1, 100), "field": _str(1, 200), "data_class": cls,
        "handling": _enum("ALLOW", "MASK", "PSEUDONYMIZE", "BLOCK")}, optional=("field",))
    s["CustomRecognizer"] = _obj({"recognizer_id": _str(1, 100), "kind": _enum("REGEX", "DENY_LIST"),
                                  "pattern": _str(1, 500), "data_class": cls})
    s["RecognizerConfig"] = _obj({
        "entities": _arr(_str(1, 100, pattern="^[A-Z_]+$"), 100, unique=True), "min_score": dec,
        "custom_recognizers": _arr(ref("CustomRecognizer"), 100)},
        description="The privacy filter always fails closed. No field switches that off.")
    s["DestinationRule"] = _obj({"destination": _str(1, 200), "max_data_class": cls})
    s["PrivacyPolicy"] = _obj({
        **vcommon, "classification_rules": _arr(ref("ClassificationRule"), 500),
        "recognizer_config": ref("RecognizerConfig"), "destination_allowlist": _arr(ref("DestinationRule"), 200),
        "created_at": ts})
    s["PrivacyPolicyCreate"] = _obj({
        "name": name, "classification_rules": _arr(ref("ClassificationRule"), 500),
        "recognizer_config": ref("RecognizerConfig"), "destination_allowlist": _arr(ref("DestinationRule"), 200),
        "base_version_no": base_ver}, optional=("base_version_no",))

    # runs, context and stream
    s["RunAccepted"] = _obj({"run_id": ident, "status": {"type": "string", "enum": ["QUEUED"]},
                             "status_link": _str(1, 500), "events_link": _str(1, 500), "revision": _int(1)})
    s["CancelRequest"] = _obj({"expected_control_revision": {"type": "integer"}, "reason": _str(None, 500)},
                              optional=("expected_control_revision", "reason"))
    s["ContextSectionView"] = _obj({
        "kind": _enum("TRUSTED_INSTRUCTIONS", "TASK_STATE", "TOOL_SCHEMAS", "EVIDENCE", "HISTORY"),
        "item_count": _int(0), "estimated_tokens": _int(0)})
    s["ContextFactRef"] = _obj({"entity_id": ident, "revision_no": _int(1), "provenance_ref": n(_str(None, 200))})
    s["ContextNote"] = _obj({"kind": _enum("COMPACTION", "RETRIEVAL", "INVALIDATION"), "code": _str(1, 100),
                             "detail": n(_str(None, 300))})
    s["ContextDependencyRef"] = _obj({"dep_type": _str(1, 50), "dep_id": _str(1, 100), "revision_no": _int(0)})
    s["ContextBudgetView"] = _obj({"context_limit": _int(0), "output_reserve": _int(0), "safety_margin": _int(0),
                                   "working_input_limit": _int(0), "granted": _map(_int(0), None, 20)})
    s["ContextModelCall"] = _obj({
        "id": ident, "model_profile_id": ident, "outcome": _enum("PROPOSAL", "FAILED", "DISCARDED_STALE"),
        "failure_code": n(_str(None, 100)), "reserved_tokens": _int(0), "usage": ref("Usage"), "started_at": ts,
        "finished_at": n(ts)})
    s["ContextEnvelopeView"] = _obj({
        "envelope_id": ident, "step_id": n(ident), "plan_revision_no": _int(1), "envelope_hash": hexh,
        "dependency_vector_hash": hexh, "composition": _arr(ref("ContextSectionView"), 20),
        "fact_revisions": _arr(ref("ContextFactRef"), 1000), "selected_capability_ids": _arr(ident, 200),
        "notes": _arr(ref("ContextNote"), 100), "token_budget": _int(1), "estimated_input_tokens": _int(0),
        "input_tokens": ref("Count"), "invalidated_at": n(ts), "invalidation_reason": n(_str(None, 200)),
        "dependency_revisions": _arr(ref("ContextDependencyRef"), 1000), "budget": n(ref("ContextBudgetView")),
        "sanitization": _map(_int(0), None, 100), "destination_class": n(ref("Classification")),
        "estimator": n(_str(None, 64)), "model_calls": _arr(ref("ContextModelCall"), 20),
        "created_at": ts}, description="Metadata only. Prompt text is never returned.")
    s["RunContext"] = _obj({"run_id": ident, "step_id": n(ident),
                            "envelopes": _arr(ref("ContextEnvelopeView"), 100)})
    s["RunEventDataRunCreated"] = _obj({"status": {"type": "string", "enum": ["QUEUED"]}, "mode": ref("RunMode"),
                                        "contract_revision_id": ident})
    s["RunEventDataStatusChanged"] = _obj({"from": ref("RunStatus"), "to": ref("RunStatus"),
                                           "event": _str(None, 100), "reason_code": n(_str(None, 100))})
    s["RunEventDataCommandAccepted"] = _obj({"command_id": ident, "command_seq": {"type": "integer"},
                                             "type": ref("CommandType")})
    s["RunEventDataCommandApplied"] = _obj({"command_id": ident, "command_type": ref("CommandType"),
                                            "boundary": _str(None, 100)})
    s["RunEventDataCommandRejected"] = _obj({"command_id": ident, "reason_code": _str(None, 100),
                                             "boundary": _str(None, 100)})
    s["RunEventDataStepStarted"] = _obj({"kind": _str(None, 100)})
    s["RunEventDataStepFinished"] = _obj({"kind": _str(None, 100), "ok": {"type": "boolean"},
                                          "reason_code": n(_str(None, 100)), "outcome": _str(None, 100)},
                                         optional=("ok", "reason_code", "outcome"))
    s["RunEventDataOther"] = {
        "type": "object", "maxProperties": 50, "additionalProperties": {"type": ["string", "number", "boolean", "null"]},
        "description": "Scalar values only. The data shape of the remaining event types is added with the handler "
                       "that emits them (additive, API-S-02)."}
    s["RunEventData"] = {"anyOf": [ref(k) for k in (
        "RunEventDataRunCreated", "RunEventDataStatusChanged", "RunEventDataCommandAccepted",
        "RunEventDataCommandApplied", "RunEventDataCommandRejected", "RunEventDataStepStarted",
        "RunEventDataStepFinished", "RunEventDataOther")]}
    s["ArtifactRef"] = _obj({"artifact_id": ident})
    s["StreamSnapshotRequired"] = _obj({"reason": {"type": "string", "enum": ["CURSOR_EXPIRED"]}})
    s["StreamClosing"] = _obj({"reason": _enum("AUTH_EXPIRED", "PERMISSION_REVOKED", "SESSION_REVOKED",
                                               "SLOW_CLIENT", "SHUTDOWN", "RUN_UNAVAILABLE")})
    s["RunEvent"] = _obj({
        "event_id": ident, "run_id": ident, "sequence": _int(1), "type": ref("RunEventType"), "occurred_at": ts,
        "control_revision": _int(0), "step_id": ident, "action_id": ident, "attempt_id": ident,
        "trace_id": _str(32, 32, pattern="^[0-9a-f]{32}$"), "data": ref("RunEventData"),
        "data_ref": ref("ArtifactRef")}, optional=("step_id", "action_id", "attempt_id", "trace_id", "data", "data_ref"),
        description="Exactly one of data and data_ref is present (API-S-01).",
        oneOf=[{"required": ["data"]}, {"required": ["data_ref"]}])

    # evaluation and activation
    prov = _obj({"source": _str(1, 200), "description": _str(None, 1000)}, optional=("description",))
    s["EvalProvenance"] = prov
    s["EvalCaseInput"] = _obj({
        "case_key": _str(1, 100), "split": _enum("TRAIN_DEV", "HOLDOUT"), "adversarial": {"type": "boolean"},
        "input_artifact_id": ident, "expected": jd, "assertions": _arr(_str(1, 100), 50), "feedback_id": ident},
        optional=("adversarial", "feedback_id"))
    designation = _enum("SYNTHETIC", "PUBLIC", "SANITIZED_FEEDBACK")
    s["EvalDataset"] = _obj({
        "id": ident, "name": name, "version_no": _int(1), "content_hash": hexh, "designation": designation,
        "provenance": ref("EvalProvenance"), "data_handling": _str(1, 500), "case_count": _int(0),
        "holdout_count": _int(0), "created_by": ident, "created_at": ts})
    s["EvalDatasetCreate"] = _obj({
        "name": name, "designation": designation, "cases": _arr(ref("EvalCaseInput"), 1000, lo=1),
        "artifact_id": ident, "provenance": ref("EvalProvenance"), "data_handling": _str(1, 500)},
        optional=("cases", "artifact_id"), oneOf=[{"required": ["cases"]}, {"required": ["artifact_id"]}])
    s["EvalRunCreate"] = _obj({"dataset_id": ident, "contract_revision_id": ident, "kind": ref("EvalKind"),
                               "baseline_run_id": ident, "snapshot_ref": ident},
                              optional=("baseline_run_id", "snapshot_ref"))
    s["EvalRunAccepted"] = _obj({"eval_run_id": ident, "status_link": _str(1, 500)})
    s["EvalCaseFailure"] = _obj({"case_key": _str(1, 100), "outcome": _enum("FAIL", "INCONCLUSIVE", "ERROR"),
                                 "reason_code": n(_str(None, 100))})
    s["EvalBaselineComparison"] = _obj({"baseline_run_id": ident, "pass_rate_delta": n(dec),
                                        "regressions": _int(0)})
    s["EvalSummary"] = _obj({
        "denominator": _int(0), "passed": _int(0), "failed": _int(0), "inconclusive": _int(0), "errored": _int(0),
        "pass_rate": n(dec), "critical_failures": _int(0), "case_failures": _arr(ref("EvalCaseFailure"), 200),
        "baseline": n(ref("EvalBaselineComparison")), "usage": n(ref("Usage")),
        "known_limitations": _arr(_str(1, 500), 50)},
        description="pass_rate is null when the denominator is 0.")
    s["EvalEnvironment"] = _obj({"app_version": _str(1, 100), "runtime": _str(1, 100), "model_profile_id": n(ident)})
    estate = _enum("QUEUED", "RUNNING", "COMPLETED", "FAILED", "INCONCLUSIVE")
    s["EvalRunSummary"] = _obj({
        "id": ident, "dataset_id": ident, "contract_revision_id": ident, "kind": ref("EvalKind"), "state": estate,
        "baseline_run_id": n(ident), "denominator": n(_int(0)), "passed": n(_int(0)), "started_at": n(ts),
        "finished_at": n(ts), **created, "revision": _int(1)})
    s["EvalRun"] = _obj({
        "id": ident, "dataset_id": ident, "contract_revision_id": ident, "kind": ref("EvalKind"), "state": estate,
        "dataset_hash": hexh, "grader_hash": hexh, "config_hash": hexh, "snapshot_ref": n(ident),
        "baseline_run_id": n(ident), "replay_marker": {"type": "boolean"}, "write_count": _int(0),
        "summary": n(ref("EvalSummary")), "environment": ref("EvalEnvironment"), "started_at": n(ts),
        "finished_at": n(ts), "requested_by": ident, **created, "revision": _int(1)})
    s["ActivationScope"] = _obj({"modes": _arr(ref("RunMode"), 3, lo=1, unique=True)})
    s["ActivationCreate"] = _obj({
        "contract_revision_id": ident, "eval_run_id": ident, "capability_ids": _arr(ident, 200, lo=1, unique=True),
        "expires_at": ts, "scope": ref("ActivationScope")})
    astatus = _enum("ACTIVE", "STALE", "REVOKED", "EXPIRED")
    s["Activation"] = _obj({
        "id": ident, "contract_revision_id": ident, "scope": ref("ActivationScope"),
        "capability_ids": _arr(ident, 200), "manifest_hash": hexh, "hash_version": _int(1), "status": astatus,
        "effective_status": astatus, "stale_reason": n(_str(None, 100)), "eval_run_id": ident,
        "approver_principal_id": ident, "expires_at": ts, "revoked_by": n(ident), "revoked_at": n(ts),
        "revoke_reason": n(_str(None, 2000)), **created, "revision": _int(1)})

    # feedback
    fkind = _enum("PLAN", "INCORRECT_RESULT", "FAILURE", "OTHER")
    s["FeedbackCreate"] = _obj({"run_id": ident, "action_id": ident, "kind": fkind, "annotation": _str(1, 4000)},
                               optional=("run_id", "action_id"))
    s["FeedbackReview"] = _obj({"decision": _enum("ACCEPT", "REJECT"), "sanitized_annotation": _str(1, 4000),
                                "reason": _str(1, 2000)}, optional=("sanitized_annotation",))
    s["Feedback"] = _obj({
        "id": ident, "run_id": n(ident), "action_id": n(ident), "kind": fkind, "annotation": _str(1, 4000),
        "sanitized": {"type": "boolean"}, "review_state": _enum("PENDING", "ACCEPTED", "REJECTED"),
        "reviewed_by": n(ident), "reviewed_at": n(ts), "submitted_by": ident, **created, "revision": _int(1)})

    # audit, operations, artifacts
    s["AuditEvent"] = _obj({
        "id": ident, "occurred_at": ts, "run_id": n(ident), "action_id": n(ident), "event_type": _str(1, 100),
        "actor_kind": _enum("HUMAN", "SERVICE", "SYSTEM"), "actor_principal_id": n(ident),
        "decision": {"anyOf": [_enum("ALLOW", "DENY", "APPROVAL_REQUIRED", "N_A"), {"type": "null"}]},
        "rule_ids": n(_arr(_str(1, 100), 100)), "reason_code": n(_str(None, 100)), "request_id": n(_str(None, 64)),
        "trace_id": n(_str(32, 32, pattern="^[0-9a-f]{32}$")), "data": jd, "data_ref": n(ident)})
    s["AuditExportFilter"] = _obj({"from": ts, "to": ts, "run_id": ident, "action_id": ident,
                                   "event_type": _str(1, 100)}, optional=("run_id", "action_id", "event_type"))
    fmt = _enum("ndjson", "csv")
    s["AuditExportCreate"] = _obj({"filter": ref("AuditExportFilter"), "format": fmt})
    s["AuditExportLinks"] = _obj({"self": ref("Link"), "artifact": ref("Link")}, optional=("artifact",))
    s["AuditExport"] = _obj({
        "id": ident, "requested_by": ident, "filter": ref("AuditExportFilter"), "format": fmt,
        "state": _enum("REQUESTED", "RUNNING", "READY", "FAILED", "EXPIRED"), "artifact_id": n(ident),
        "row_count": n(_int(0)), "expires_at": ts, "error_code": n(_str(None, 100)),
        "links": ref("AuditExportLinks"), **created, "revision": _int(1)})
    s["OperationsMetric"] = _obj({"name": _str(1, 100), "value": n(dec),
                                  "state": _enum("MEASURED", "UNKNOWN", "UNAVAILABLE"), "unit": _str(None, 20)})
    s["OperationsQueue"] = _obj({"name": _str(1, 100), "depth": ref("Count"), "oldest_age_seconds": ref("Count")})
    s["OperationsConnector"] = _obj({"connector_revision_id": ident, "health_state": health_s,
                                     "circuit_state": ref("CircuitState")})
    s["OperationsRecovery"] = _obj({"state": _enum("OK", "DEGRADED", "UNKNOWN"),
                                    "pending_reconciliations": ref("Count")})
    s["OperationsFreshness"] = _obj({"computed_at": ts, "max_age_seconds": _int(0)})
    s["Operations"] = _obj({
        "window": _str(2, 8, pattern="^[0-9]{1,4}[mhd]$"), "sample_count": ref("Count"),
        "metrics": _arr(ref("OperationsMetric"), 200), "queues": _arr(ref("OperationsQueue"), 50),
        "connectors": _arr(ref("OperationsConnector"), 500), "recovery_status": ref("OperationsRecovery"),
        "freshness": ref("OperationsFreshness")}, description="Unknown is never reported as zero.")
    s["Artifact"] = _obj({
        "id": ident,
        "kind": _enum("INPUT_FILE", "REVIEW_PAYLOAD", "CONTEXT_REF", "RESPONSE", "REPORT", "EXPORT",
                      "PROMPT_TEMPLATE", "ATTACHMENT"),
        "content_type": _enum("text/csv", "text/plain", "application/json", "application/pdf",
                              "application/x-ndjson"),
        "byte_size": _int(0), "checksum_sha256": hexh, "sensitivity": cls, "retention_class": _str(1, 100),
        "expires_at": n(ts), "legal_hold": {"type": "boolean"}, "state": _enum("ACTIVE", "DELETED"),
        "created_by": n(ident), "source_run_id": n(ident), "original_name": n(_str(None, 255)), "created_at": ts},
        description="No storage reference is exposed.")
    s["ArtifactUpload"] = _obj({
        "file": {"type": "string", "format": "binary"}, "kind": _enum("INPUT_FILE", "ATTACHMENT"),
        "sensitivity": cls, "original_name": _str(1, 255)}, optional=("original_name",))

    # administration
    s["ExternalPrincipalRef"] = _obj({"issuer": _str(1, 500), "subject": _str(1, 255)})
    s["Membership"] = _obj({
        "id": ident, "principal": ref("PrincipalRef"), "role_key": _str(1, 100), "status": _enum("ACTIVE", "REVOKED"),
        "granted_by": ident, "revoked_by": n(ident), "revoked_at": n(ts), "reason": n(_str(None, 2000)),
        **created, "revision": _int(1)})
    s["MembershipCreate"] = _obj({"principal_ref": ref("ExternalPrincipalRef"), "role_key": _str(1, 100)})
    s["MembershipUpdate"] = _obj({"status": {"type": "string", "enum": ["REVOKED"]}, "role_key": _str(1, 100),
                                  "reason": _str(1, 2000)}, optional=("status", "role_key"),
                                 anyOf=[{"required": ["status"]}, {"required": ["role_key"]}])
    s["Grant"] = _obj({
        "id": ident, "principal_id": ident, "permission": perm, "resource_type": _str(1, 100),
        "resource_id": n(ident), "status": _enum("ACTIVE", "REVOKED"), "expires_at": n(ts), "granted_by": ident,
        "revoked_at": n(ts), **created, "revision": _int(1)})
    s["GrantCreate"] = _obj({"principal_id": ident, "permission": perm, "resource_type": _str(1, 100),
                             "resource_id": ident, "expires_at": ts}, optional=("resource_id", "expires_at"))
    quota = lambda: n(_int(0))  # noqa: E731
    qnames = ("max_concurrent_runs", "max_runs_per_hour", "max_artifact_bytes_each", "max_artifact_bytes_total")
    s["WorkspaceQuotas"] = _obj({k: quota() for k in qnames},
                                description="null means not configured and is treated as deny where a quota must exist.")
    s["WorkspaceQuotasUpdate"] = _obj({k: quota() for k in qnames}, optional=qnames)
    classes = ["config", "business", "evidence", "audit", "operational", "ephemeral", "artifact"]
    retention = _map(_int(1, 3650), classes, hi=len(classes))
    ceilings = _map(dec, kinds, hi=len(kinds))
    s["WorkspaceSettings"] = _obj({
        "quotas": ref("WorkspaceQuotas"), "run_budget_ceilings": ceilings, "retention_days": retention,
        "updated_by": n(ident), "updated_at": ts, "revision": _int(1)})
    s["WorkspaceSettingsUpdate"] = _obj({
        "quotas": ref("WorkspaceQuotasUpdate"), "run_budget_ceilings": ceilings, "retention_days": retention},
        optional=("quotas", "run_budget_ceilings", "retention_days"))
    return s


def gateway_schemas(text: str, errors: list[dict], base: dict) -> dict:
    sec = section(text, "## 8. Proposal schema", "## 9. Port signatures")
    block = re.search(r"```json\n(.*?)```", sec, re.S).group(1)
    js = json.loads(block)

    def rewrite(o):
        if isinstance(o, dict):
            return {k: (re.sub(r"^#/\$defs/", "#/components/schemas/Proposal_", v) if k == "$ref" else rewrite(v))
                    for k, v in o.items() if k not in ("$schema", "$id")}
        if isinstance(o, list):
            return [rewrite(x) for x in o]
        return o

    sch = {f"Proposal_{k}": rewrite(v) for k, v in js["$defs"].items()}
    sch["Proposal"] = {"oneOf": rewrite(js["oneOf"]), "discriminator": {"propertyName": "kind"},
                       "x-relayforge-jsonschema-id": js["$id"]}
    fail_codes = re.search(r"failure: \{ code: ((?:\"[A-Z_]+\"\|?)+)", text)
    fail_codes = re.findall(r'"([A-Z_]+)"', fail_codes.group(1))
    sections = re.search(r"sections: \[ \{ kind: ((?:\"[A-Z_]+\"\|?)+)", text)
    sections = re.findall(r'"([A-Z_]+)"', sections.group(1))
    dest = ["PUBLIC", "INTERNAL", "CONFIDENTIAL", "RESTRICTED"]
    sch["ProposalRequest"] = S(
        required=["request_id", "correlation", "schema_id", "schema_version", "model_profile", "context", "budget"],
        properties={
            "request_id": UUID,
            "correlation": S(required=["run_id", "step_id", "plan_revision", "trace_id"], properties={
                "run_id": UUID, "step_id": UUID, "plan_revision": {"type": "integer"},
                "trace_id": {"type": ["string", "null"], "pattern": "^[0-9a-f]{32}$"}}),
            "schema_id": {"const": "relayforge.proposal"}, "schema_version": {"const": 1},
            "model_profile": S(required=["profile_id", "fingerprint"], properties={
                "profile_id": UUID, "fingerprint": HEX64}),
            "context": S(required=["envelope_id", "envelope_hash", "dependency_vector_hash", "destination_class",
                                   "allowed_capabilities", "sections"], properties={
                "envelope_id": UUID, "envelope_hash": HEX64, "dependency_vector_hash": HEX64,
                "destination_class": {"type": "string", "enum": dest},
                "allowed_capabilities": {"type": "array", "items": S(
                    required=["capability_id", "capability_version", "name", "input_schema"], properties={
                        "capability_id": UUID, "capability_version": {"type": "integer"},
                        "name": {"type": "string"}, "input_schema": {"type": "object"}})},
                "sections": {"type": "array", "items": S(required=["kind", "untrusted", "text"], properties={
                    "kind": {"type": "string", "enum": sections}, "untrusted": {"type": "boolean"},
                    "text": {"type": "string"}})}}),
            "budget": S(required=["max_input_tokens", "max_output_tokens", "deadline_ms"], properties={
                "max_input_tokens": {"type": "integer"}, "max_output_tokens": {"type": "integer"},
                "deadline_ms": {"type": "integer"}})})
    sch["ProposalResponse"] = S(
        required=["request_id", "status", "proposal", "failure", "usage", "provider"], properties={
            "request_id": UUID, "status": {"type": "string", "enum": ["OK", "FAILED"]},
            "proposal": NULLABLE(ref("Proposal")),
            "failure": NULLABLE(S(required=["code", "retryable", "safe_message"], properties={
                "code": {"type": "string", "enum": fail_codes}, "retryable": {"type": "boolean"},
                "safe_message": {"type": "string", "maxLength": 300}})),
            "usage": ref("Usage"),
            "provider": S(required=["model_id_reported"], properties={
                "model_id_reported": {"type": ["string", "null"]}})},
        description="proposal is present iff status is OK. failure is present iff status is FAILED.")
    for k in ("Count", "Usage", "ErrorEnvelope", "ErrorFieldError"):
        sch[k] = base[k]
    return sch


def error_envelope(errors: list[dict]) -> dict:
    return S(required=["code", "message", "request_id", "retryable"], properties={
        "code": {"type": "string", "enum": [e["code"] for e in errors]},
        "message": {"type": "string"}, "request_id": {"type": "string"}, "retryable": {"type": "boolean"},
        "field_errors": {"type": "array", "items": ref("ErrorFieldError")},
        "details": {"type": "object", "maxProperties": 20,
                    "x-relayforge-json-document": "Bounded and safe: rule IDs, current revision, retry advice (API-C-12)."}})


# ---------------------------------------------------------------- operations
HEADERS = {
    "Idempotency-Key": {"name": "Idempotency-Key", "in": "header", "required": True, "schema": {
        "type": "string", "minLength": 8, "maxLength": 200, "pattern": "^[\\x20-\\x7E]{8,200}$"}},
    "If-Match": {"name": "If-Match", "in": "header", "required": True, "schema": {"type": "string"},
                 "description": 'Quoted revision, for example "8"'},
    "X-Request-ID": {"name": "X-Request-ID", "in": "header", "required": False, "schema": {
        "type": "string", "pattern": "^[A-Za-z0-9._-]{1,64}$"}},
    "Last-Event-ID": {"name": "Last-Event-ID", "in": "header", "required": False,
                      "schema": {"type": "integer", "minimum": 0}},
}
RESP_HEADERS = {
    "X-Request-ID": {"schema": {"type": "string"}},
    "Cache-Control": {"schema": {"type": "string", "const": "no-store"}},
    "ETag": {"schema": {"type": "string"}},
    "Idempotent-Replayed": {"schema": {"type": "string", "enum": ["true"]}},
    "Retry-After": {"schema": {"type": "integer", "minimum": 0}, "description": "Seconds"},
}


def known_name(n: str, schemas: dict) -> bool:
    return n in schemas


def schema_for(cell: str, schemas: dict, extra: dict) -> dict | None:
    """Map a request or response cell to a schema. New named inline objects are added to `extra`."""
    c = cell.replace("`", "").strip()
    c = re.sub(r"^\d{3}\s+", "", c)
    m = re.match(r"Page<(\w+)(\s*\{.*?\})?>", c)
    if m:
        name = m.group(1)
        if m.group(2):
            extra[name] = inline_object(m.group(2))
        extra[f"Page_{name}"] = S(required=["items", "next_cursor"], properties={
            "items": {"type": "array", "items": ref(name)}, "next_cursor": {"type": ["string", "null"]}})
        return ref(f"Page_{name}")
    m = re.match(r"(\w+)\s*(\{.*)", c, re.S)
    if m and m.group(1) not in ("none",):
        name, rest = m.group(1), m.group(2)
        if name in schemas or name[0].isupper():
            end = balanced(rest, 0)
            extra.setdefault(name, inline_object(rest[:end]))
            return ref(name)
    if c.startswith("{"):
        return inline_object(c[: balanced(c, 0)])
    m = re.match(r"([A-Z]\w+)\b", c)
    if m and m.group(1) in schemas:
        return ref(m.group(1))
    return None


# Operations the backend already serves keep their query parameter schemas, which tests/contract compares with
# the application. All other query parameters are typed here.
IMPLEMENTED_QUERY = {"API-001", "API-002", "API-004", "API-040", "API-041", "API-042", "API-043", "API-044",
                     "API-045", "API-049"}
QUERY_ENUMS = {
    ("API-010", "protocol"): ["SQL", "FILE", "REST", "MCP", "BUILTIN"],
    ("API-010", "lifecycle_state"): ["DISCONNECTED", "REGISTERED", "VALIDATING", "VALIDATED", "FAILED",
                                     "SHADOW_READY", "REVOKED", "STALE"],
    ("API-015", "effect_class"): ["READ", "WRITE"],
    ("API-063", "state"): ["QUEUED", "RUNNING", "COMPLETED", "FAILED", "INCONCLUSIVE"],
    ("API-070", "status"): ["ACTIVE", "STALE", "REVOKED", "EXPIRED"],
    ("API-081", "review_state"): ["PENDING", "ACCEPTED", "REJECTED"],
    ("API-110", "status"): ["ACTIVE", "REVOKED"],
}
QUERY_BY_NAME = {
    "from": {"type": "string", "format": "date-time"}, "to": {"type": "string", "format": "date-time"},
    "q": {"type": "string", "minLength": 1, "maxLength": 200},
    "cursor": {"type": "string", "maxLength": 1000},
    "event_type": {"type": "string", "minLength": 1, "maxLength": 100},
    "status": {"type": "string", "pattern": "^[A-Z_]{1,50}$"},
    "download": {"type": "boolean", "default": False},
    "diff_from": {"type": "integer", "minimum": 1},
    "window": {"type": "string", "pattern": "^[0-9]{1,4}[mhd]$"},
}


def query_schema(api_id: str, name: str, default: dict) -> dict:
    if (api_id, name) in QUERY_ENUMS:
        return {"type": "string", "enum": QUERY_ENUMS[(api_id, name)]}
    if api_id == "API-025":
        return {"type": "integer", "minimum": 1}
    if name.endswith("_id"):
        return UUID
    return QUERY_BY_NAME.get(name, default)


def build_operation(ep: dict, schemas: dict, extra: dict) -> dict:
    path = ep["path"].split("?")[0]
    params = [{"name": n, "in": "path", "required": True, "schema": {"type": "string", "format": "uuid"}}
              for n in re.findall(r"\{(\w+)\}", path)]
    qs = re.search(r"\?(.*)$", ep["path"])
    if qs:
        for part in qs.group(1).split("&"):
            params.append({"name": part.split("=")[0], "in": "query", "required": True,
                           "schema": {"type": "string"}})
    cells = ticks(ep["request"])
    if ep["method"] == "GET":
        for t in cells:
            m = re.fullmatch(r"([a-z_]+)(\?)?", t)
            if m and m.group(1) not in {p["name"] for p in params}:
                n = m.group(1)
                sch = {"type": "integer", "minimum": 1, "maximum": 200, "default": 50} if n == "limit" else {
                    "type": "string"}
                params.append({"name": n, "in": "query", "required": False if (m.group(2) or n in (
                    "limit", "cursor")) else True, "schema": sch})
    if ep["id"] not in IMPLEMENTED_QUERY:
        for prm in params:
            if prm["in"] == "query" and prm["name"] != "limit":
                prm["schema"] = query_schema(ep["id"], prm["name"], prm["schema"])
    status = parse_status(ep["status"])
    ok = sorted(s for s in status if 200 <= s < 300)
    if not ok:
        raise Fail(f"{ep['id']}: no 2xx status")
    success = ok[0]
    idem = ep["idem"]
    mutating = ep["method"] != "GET"
    has_ik = bool(re.match(r"IK\b", idem))
    exempt = re.match(r"NO-IK:\s*(.+)$", idem)
    if has_ik:
        params.append({"$ref": "#/components/parameters/IdempotencyKey"})
    if re.search(r"\bIM\b", idem):
        params.append({"$ref": "#/components/parameters/IfMatch"})
    if "Last-Event-ID" in ep["request"]:
        params.append({"$ref": "#/components/parameters/LastEventId"})
    params.append({"$ref": "#/components/parameters/RequestId"})
    op: dict = {"operationId": ep["id"].lower().replace("-", "_"), "summary": f"{ep['method']} {path}",
                "tags": [ep["tag"]], "parameters": params,
                "x-relayforge-id": ep["id"], "x-permission": ep["permission"].strip("`"),
                "x-idempotency-and-cas": idem, "x-audit-event": ep["audit"].strip("`") or "none",
                "x-tier": ep["tier"], "x-added-route": ep["added"]}
    if path.startswith("/health"):
        op["security"] = []
    if exempt:
        op["x-idempotency-exempt"] = exempt.group(1).strip()
    if mutating:
        op["x-csrf"] = {"header": "X-CSRF-Token", "required_for": "cookie-session",
                        "origin_check": True, "bearer": "exempt"}
    if mutating and not has_ik and not exempt and ep["method"] in ("POST", "PUT", "PATCH"):
        raise Fail(f"{ep['id']}: a mutation needs IK or `NO-IK: <reason>`")
    if mutating and ep["request"] not in ("none",):
        body = schema_for(ep["request"], schemas, extra)
        if body is None and ep["request"].startswith("multipart"):
            body = ref(next(n for n in ticks(ep["request"]) if n in schemas))
        if body is None:
            body = {"type": "object", "description": ep["request"].replace("`", "")}
        if not ep["request"].startswith("multipart") and "Content-Type" not in ep["request"]:
            op["requestBody"] = {"required": True, "content": {"application/json": {"schema": body}}}
        else:
            op["requestBody"] = {"required": True, "content": {
                "multipart/form-data": {"schema": body}, "application/octet-stream": {
                    "schema": {"type": "string", "format": "binary"}}}}
    resp: dict = {}
    hdr = {"X-Request-ID": {"$ref": "#/components/headers/X-Request-ID"}}
    if "ETag" in idem:
        hdr["ETag"] = {"$ref": "#/components/headers/ETag"}
    if path.startswith(("/v1", "/auth")):
        hdr["Cache-Control"] = {"$ref": "#/components/headers/Cache-Control"}
    if mutating and has_ik:
        hdr["Idempotent-Replayed"] = {"$ref": "#/components/headers/Idempotent-Replayed"}
    for code in sorted(status):
        if code == success or code in ok:
            if code == 204:
                resp[str(code)] = {"description": ep["response"].replace("`", "")[:400], "headers": hdr}
                continue
            if ep["path"].endswith("/events") and ep["method"] == "GET":
                content = {"text/event-stream": {"schema": ref("EventStreamMessage")}}
            elif path == "/v1/artifacts/{id}":
                content = {"application/json": {"schema": ref("Artifact")},
                           "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}
            else:
                sc = schema_for(ep["response"], schemas, extra)
                content = {"application/json": {"schema": sc}} if sc else {
                    "application/json": {"schema": {"type": "object"}}}
            resp[str(code)] = {"description": ep["response"].replace("`", "")[:400], "headers": hdr,
                               "content": content}
        else:
            names = status[code]
            resp[str(code)] = {"description": ("Codes: " + ", ".join(names)) if names else "Error",
                               "headers": {**hdr, **({"Retry-After": {"$ref": "#/components/headers/Retry-After"}}
                                                     if code in (429, 503, 409) else {})},
                               "content": {"application/json": {"schema": ref("ErrorEnvelope")}},
                               "x-error-codes": names}
    if path.startswith(("/v1", "/auth")):
        extra_codes = dict(GENERIC_STATUS)
        if mutating and has_ik:
            extra_codes[400] = "IDEMPOTENCY_KEY_REQUIRED"
        if re.search(r"\bIM\b", idem):
            extra_codes[412] = "PRECONDITION_FAILED"
            extra_codes[428] = "PRECONDITION_REQUIRED"
        if mutating and "requestBody" in op:
            extra_codes[422] = "VALIDATION_FAILED"
        if mutating:
            extra_codes[403] = "Forbidden (CSRF_FAILED, ORIGIN_NOT_ALLOWED, FORBIDDEN)"
        for code, desc in extra_codes.items():
            if str(code) not in resp:
                resp[str(code)] = {"description": desc, "headers": hdr,
                                   "content": {"application/json": {"schema": ref("ErrorEnvelope")}}}
    op["responses"] = {k: resp[k] for k in sorted(resp)}
    return op


def common_components(errors: list[dict], reasons: dict, perms: list[str]) -> dict:
    return {
        "parameters": {
            "IdempotencyKey": HEADERS["Idempotency-Key"], "IfMatch": HEADERS["If-Match"],
            "RequestId": HEADERS["X-Request-ID"], "LastEventId": HEADERS["Last-Event-ID"]},
        "headers": {k: v for k, v in RESP_HEADERS.items()},
        "securitySchemes": {
            "bearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"},
            "cookieAuth": {"type": "apiKey", "in": "cookie", "name": "session",
                           "description": "Same-origin session cookie. Mutations also require the CSRF mechanism "
                                          "in SECURITY.md. Bearer values are never accepted in a URL."}}}


def build_public(text: str, digest: str) -> dict:
    errors = parse_errors(text)
    reasons = parse_reason_codes(text)
    perms = parse_permissions(text)
    ev, ctrl = parse_event_types(text)
    eps = parse_endpoints(text)
    schemas = shared_schemas(text)
    schemas["ErrorEnvelope"] = error_envelope(errors)
    schemas["EventStreamMessage"] = {
        "type": "string", "description": "SSE message: `id: <sequence>`, `event: <type>`, `data: <JSON RunEvent>`. "
        "Heartbeat is a comment line (: keepalive)."}
    schemas["RunEventType"] = {"type": "string", "enum": ev}
    schemas["StreamControlType"] = {"type": "string", "enum": ctrl}
    extra: dict = {}
    paths: dict = {}
    seen_ids = set()
    for ep in eps:
        if ep["id"] in seen_ids:
            raise Fail(f"duplicate {ep['id']}")
        seen_ids.add(ep["id"])
        key = ep["path"].split("?")[0]
        paths.setdefault(key, {})[ep["method"].lower()] = build_operation(ep, schemas, extra)
    for k, v in sorted(extra.items()):
        if k not in schemas or schemas[k].get("x-relayforge-skeleton"):
            if not (v.get("x-relayforge-skeleton") and k in schemas):
                schemas[k] = v
    comps = common_components(errors, reasons, perms)
    comps["schemas"] = {k: schemas[k] for k in sorted(schemas)}
    tags = []
    for ep in eps:
        if ep["tag"] not in tags:
            tags.append(ep["tag"])
    return {
        "openapi": "3.1.0",
        "info": {"title": "RelayForge API", "version": "1.0.0-provisional",
                 "description": "Generated by scripts/gen_openapi.py from docs/API_CONTRACTS.md. Do not edit. "
                                "Freeze is provisional until TASK-04 is DONE."},
        "security": [{"bearerAuth": []}, {"cookieAuth": []}],
        "tags": [{"name": t} for t in tags],
        "paths": {k: paths[k] for k in sorted(paths)},
        "components": comps,
        "x-relayforge-source": {"file": "docs/API_CONTRACTS.md", "sha256": digest},
        "x-relayforge-error-catalogue": errors,
        "x-relayforge-reason-codes": reasons,
        "x-relayforge-permissions": perms,
        "x-relayforge-stream-control-events": ctrl,
    }


def build_gateway(text: str, digest: str, public: dict) -> dict:
    errors = parse_errors(text)
    base = public["components"]["schemas"]
    sch = gateway_schemas(text, errors, base)
    sch["ErrorEnvelope"] = base["ErrorEnvelope"]
    sch["ErrorFieldError"] = base["ErrorFieldError"]
    sch["Link"] = base["Link"]
    err = {"content": {"application/json": {"schema": ref("ErrorEnvelope")}}}
    return {
        "openapi": "3.1.0",
        "info": {"title": "RelayForge internal reasoning gateway", "version": "1.0.0-provisional",
                 "description": "Trusted worker to gateway only. Not routable from browsers or public networks. "
                                "Generated from docs/API_CONTRACTS.md section 7 and 8."},
        "security": [{"serviceAuth": []}],
        "paths": {"/internal/v1/proposals": {"post": {
            "operationId": "api_g_02", "summary": "POST /internal/v1/proposals", "tags": ["gateway"],
            "x-relayforge-id": "API-G-02", "x-permission": "proposals:generate",
            "requestBody": {"required": True, "content": {"application/json": {
                "schema": ref("ProposalRequest")}}},
            "responses": {
                "200": {"description": "Proposal or typed failure, always with usage",
                        "content": {"application/json": {"schema": ref("ProposalResponse")}}},
                "401": {"description": "SERVICE_AUTH_FAILED", **err},
                "403": {"description": "FORBIDDEN", **err},
                "413": {"description": "PAYLOAD_TOO_LARGE", **err},
                "422": {"description": "VALIDATION_FAILED", **err},
                "429": {"description": "RATE_LIMITED, with Retry-After", **err},
                "503": {"description": "OVERLOADED or SERVICE_UNAVAILABLE, with Retry-After", **err}}}}},
        "components": {
            "securitySchemes": {"serviceAuth": {
                "type": "http", "scheme": "bearer", "bearerFormat": "scoped short-lived signed service token "
                "(audience gateway). mTLS is the alternative, chosen at deployment (SECURITY.md)."}},
            "schemas": {k: sch[k] for k in sorted(sch)}},
        "x-relayforge-source": {"file": "docs/API_CONTRACTS.md", "sha256": digest},
    }


# ---------------------------------------------------------------- ports
def build_ports(text: str, digest: str) -> dict:
    sec = section(text, "## 9. Port signatures (PORT)", "### 9.4 Port errors")
    ports = []
    cur = None
    for line in sec.splitlines():
        m = re.match(r"class (\w+)\(Protocol\):\s*#\s*(PORT-\d+)", line)
        if m:
            cur = {"id": m.group(2), "name": m.group(1), "methods": []}
            ports.append(cur)
            continue
        if line.startswith("class ") or line.startswith("```"):
            cur = None
        m = re.match(r"    (?:async )?def (\w+)\(", line)
        if m and cur is not None and m.group(1) not in ("__aenter__", "__aexit__"):
            cur["methods"].append(m.group(1))
        if m and cur is not None and m.group(1) in ("__aenter__", "__aexit__"):
            cur["methods"].append(m.group(1))
    # the dataclass PORT-16 is a descriptor, not a Protocol
    d = re.search(r"class AdapterDescriptor:\s*#\s*(PORT-16)(.*?)\n```", sec, re.S)
    fields = re.findall(r"^    (\w+):", d.group(2), re.M)
    ports.append({"id": "PORT-16", "name": "AdapterDescriptor", "kind": "dataclass", "fields": fields})
    reqs = sorted(set(re.findall(r"^\| (PORT-2[1-5]) \|", text, re.M)))
    ports.sort(key=lambda p: p["id"])
    return {"x-relayforge-source": {"file": "docs/API_CONTRACTS.md", "sha256": digest},
            "ports": ports, "requirement_ids": reqs}


# ---------------------------------------------------------------- main
def dump(o: object) -> str:
    return json.dumps(o, indent=2, ensure_ascii=False) + "\n"


def generate() -> dict[str, str]:
    raw = DOC.read_bytes()
    text = raw.decode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    public = build_public(text, digest)
    return {"openapi.json": dump(public),
            "openapi-gateway.json": dump(build_gateway(text, digest, public)),
            "ports.json": dump(build_ports(text, digest))}


def main(argv: list[str]) -> int:
    out = generate()
    if "--check" in argv:
        bad = []
        for name, content in out.items():
            p = OUT / name
            if not p.exists() or p.read_text(encoding="utf-8") != content:
                bad.append(f"contracts/{name}")
        if bad:
            print("contract drift, run: python scripts/gen_openapi.py")
            for b in bad:
                print(f"  {b}")
            return 1
        print("contracts match docs/API_CONTRACTS.md")
        return 0
    OUT.mkdir(exist_ok=True)
    for name, content in out.items():
        (OUT / name).write_text(content, encoding="utf-8", newline="\n")
        print(f"wrote contracts/{name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
