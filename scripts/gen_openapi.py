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
            "inputs": {"type": "object"},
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
            "material_arguments": {"type": "object"}, "desired_outcome": {"type": "string"},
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
    # section 4 names the schemas below as following DATA_MODEL columns. They are skeletons until TASK-17.
    stub_names = re.search(r"Further resource schemas \(([^)]*)\)", sec).group(1)
    for n in ticks(stub_names):
        sch.setdefault(n, S(properties={}, description="Skeleton. Fields follow DATA_MODEL.md minus tenant ID, "
                            "secret material and internal lease fields.",
                            **{"x-relayforge-skeleton": True}))
    return sch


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
        "details": {"type": "object"}})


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
        elif name not in schemas:
            extra[name] = S(properties={}, **{"x-relayforge-skeleton": True})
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
    if m:
        n = m.group(1)
        if n in schemas or n in ("ContractDraft", "ModelProfileCreate", "PromptVersionCreate", "PolicyCreate",
                                 "PrivacyPolicyCreate", "PrivacyPolicyCreate", "Connector", "ConnectorRevision",
                                 "Contract", "ContractRevision", "ModelProfile", "PromptVersion", "Policy",
                                 "PrivacyPolicy", "EvalDataset", "EvalRun", "Activation", "Feedback", "Artifact",
                                 "AuditExport", "Membership", "Grant", "WorkspaceSettings", "Operations",
                                 "ContractRevisionSummary", "EvalRunSummary", "AuditEvent", "Capability"):
            if n not in schemas:
                extra.setdefault(n, S(properties={}, **{"x-relayforge-skeleton": True,
                                                        "description": "Skeleton. Fields follow DATA_MODEL.md."}))
            return ref(n)
    return None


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
    status = parse_status(ep["status"])
    ok = sorted(s for s in status if 200 <= s < 300)
    if not ok:
        raise Fail(f"{ep['id']}: no 2xx status")
    success = ok[0]
    idem = ep["idem"]
    mutating = ep["method"] != "GET"
    if "IK" in idem.split(",")[0].split() or re.match(r"IK\b", idem):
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
    if mutating and "IK" not in idem and ep["method"] in ("POST", "PUT", "PATCH") and path.endswith("/decision"):
        raise Fail(f"{ep['id']}: expected IK")
    if mutating and ep["request"] not in ("none",):
        body = schema_for(ep["request"], schemas, extra)
        if body is None:
            body = {"type": "object", "description": ep["request"].replace("`", "")}
        if not ep["request"].startswith("multipart") and "Content-Type" not in ep["request"]:
            op["requestBody"] = {"required": True, "content": {"application/json": {"schema": body}}}
        else:
            op["requestBody"] = {"required": True, "content": {
                "multipart/form-data": {"schema": {"type": "object"}}, "application/octet-stream": {
                    "schema": {"type": "string", "format": "binary"}}}}
    resp: dict = {}
    hdr = {"X-Request-ID": {"$ref": "#/components/headers/X-Request-ID"}}
    if "ETag" in idem:
        hdr["ETag"] = {"$ref": "#/components/headers/ETag"}
    if path.startswith("/v1"):
        hdr["Cache-Control"] = {"$ref": "#/components/headers/Cache-Control"}
    if mutating and "IK" in idem:
        hdr["Idempotent-Replayed"] = {"$ref": "#/components/headers/Idempotent-Replayed"}
    for code in sorted(status):
        if code == success or code in ok:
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
    if path.startswith("/v1"):
        extra_codes = dict(GENERIC_STATUS)
        if mutating and "IK" in idem:
            extra_codes[400] = "IDEMPOTENCY_KEY_REQUIRED"
        if re.search(r"\bIM\b", idem):
            extra_codes[412] = "PRECONDITION_FAILED"
            extra_codes[428] = "PRECONDITION_REQUIRED"
        if mutating and "requestBody" in op:
            extra_codes[422] = "VALIDATION_FAILED"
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
    schemas["RunEvent"] = S(
        required=["event_id", "run_id", "sequence", "type", "occurred_at", "control_revision"], properties={
            "event_id": UUID, "run_id": UUID, "sequence": {"type": "integer"}, "type": ref("RunEventType"),
            "occurred_at": TS, "control_revision": {"type": "integer"}, "step_id": UUID, "action_id": UUID,
            "attempt_id": UUID, "trace_id": {"type": "string"}, "data": {"type": "object"},
            "data_ref": {"type": "object"}},
        description="Either sanitized data (bounded) or data_ref (a scoped artifact reference)")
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
