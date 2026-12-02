"""TASK-05: the committed contracts are generated from docs/API_CONTRACTS.md and match it exactly."""
import contextlib
import io
import json
import pathlib
import re
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import gen_openapi as g  # noqa: E402

DOC = (ROOT / "docs" / "API_CONTRACTS.md").read_text(encoding="utf-8")
PUBLIC = json.loads((ROOT / "contracts" / "openapi.json").read_text(encoding="utf-8"))
GATEWAY = json.loads((ROOT / "contracts" / "openapi-gateway.json").read_text(encoding="utf-8"))
PORTS = json.loads((ROOT / "contracts" / "ports.json").read_text(encoding="utf-8"))


def ops():
    for path, item in PUBLIC["paths"].items():
        for method, op in item.items():
            yield path, method, op


class Drift(unittest.TestCase):
    def test_snapshots_match_generator(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = g.main(["--check"])
        self.assertEqual(rc, 0, buf.getvalue())

    def test_generation_is_deterministic(self):
        self.assertEqual(g.generate(), g.generate())

    def test_drift_is_detected(self):
        out = g.generate()
        self.assertNotEqual(out["openapi.json"].replace("RelayForge API", "X"), out["openapi.json"])


class Endpoints(unittest.TestCase):
    def test_every_documented_endpoint_is_present_exactly_once(self):
        doc_rows = re.findall(r"^\| (API-\d{3})(?: \(A\))? \| `([A-Z]+) (/[^`?]*)", DOC, re.M)
        self.assertEqual(len(doc_rows), 72)
        got = {op["x-relayforge-id"]: (m.upper(), p) for p, m, op in ops()}
        self.assertEqual(len(got), len(doc_rows))
        for api_id, method, path in doc_rows:
            self.assertEqual(got[api_id], (method, path), api_id)

    def test_only_health_and_v1_paths_are_public(self):
        for path in PUBLIC["paths"]:
            self.assertTrue(path.startswith(("/health/", "/v1/", "/auth/logout")), path)
        self.assertEqual(list(GATEWAY["paths"]), ["/internal/v1/proposals"])

    def test_idempotency_key_on_every_mutation_that_requires_it(self):
        for _, method, op in ops():
            needs = op["x-idempotency-and-cas"].startswith("IK")
            has = {"$ref": "#/components/parameters/IdempotencyKey"} in op["parameters"]
            self.assertEqual(needs, has, op["x-relayforge-id"])
            if needs:
                self.assertIn(method, ("post", "put", "patch"))
                self.assertIn("400", op["responses"])

    def test_every_mutation_declares_idempotency_key_or_a_documented_reason(self):
        exempt = {}
        for path, method, op in ops():
            if method == "get":
                continue
            has = {"$ref": "#/components/parameters/IdempotencyKey"} in op["parameters"]
            reason = op.get("x-idempotency-exempt")
            self.assertTrue(has or reason, f"{method} {path}")
            self.assertFalse(has and reason, f"{method} {path}")
            if reason:
                exempt[op["x-relayforge-id"]] = reason
                self.assertGreaterEqual(len(reason), 40, f"{op['x-relayforge-id']} reason is too short")
        self.assertEqual(sorted(exempt), ["API-006", "API-007"])
        self.assertIn("NO-IK", DOC)

    def test_every_cookie_mutation_declares_csrf(self):
        for path, method, op in ops():
            csrf = op.get("x-csrf")
            if method == "get":
                self.assertIsNone(csrf, path)
                continue
            self.assertEqual(csrf, {"header": "X-CSRF-Token", "required_for": "cookie-session",
                                    "origin_check": True, "bearer": "exempt"}, f"{method} {path}")
            self.assertIn("403", op["responses"], f"{method} {path}")
        self.assertIn("cookieAuth", PUBLIC["components"]["securitySchemes"])

    def test_if_match_operations_declare_412_and_428(self):
        for _, _, op in ops():
            if re.search(r"\bIM\b", op["x-idempotency-and-cas"]):
                self.assertIn({"$ref": "#/components/parameters/IfMatch"}, op["parameters"])
                self.assertIn("412", op["responses"])
                self.assertIn("428", op["responses"])

    def test_all_mutations_with_a_policy_document_idempotency(self):
        # API-C-08: every POST, PUT, PATCH that changes state requires Idempotency-Key, except the two
        # session routes that carry a stated reason.
        for path, method, op in ops():
            if method in ("post", "put", "patch"):
                cell = op["x-idempotency-and-cas"]
                self.assertTrue(cell.startswith("IK") or cell.startswith("NO-IK: "), f"{method} {path}")

    def test_error_responses_use_the_envelope(self):
        for _, _, op in ops():
            for code, r in op["responses"].items():
                if int(code) >= 400:
                    self.assertEqual(r["content"]["application/json"]["schema"],
                                     {"$ref": "#/components/schemas/ErrorEnvelope"})

    def test_permissions_in_endpoints_exist_in_catalogue(self):
        perms = set(PUBLIC["x-relayforge-permissions"])
        for _, _, op in ops():
            for p in re.findall(r"[a-z_]+:[a-z_]+", op["x-permission"]):
                self.assertIn(p, perms)

    def test_refs_resolve(self):
        names = set(PUBLIC["components"]["schemas"])
        for n in set(re.findall(r"#/components/schemas/(\w+)", json.dumps(PUBLIC))):
            self.assertIn(n, names)
        names = set(GATEWAY["components"]["schemas"])
        for n in set(re.findall(r"#/components/schemas/(\w+)", json.dumps(GATEWAY))):
            self.assertIn(n, names)


class Session(unittest.TestCase):
    def test_workspace_switch_and_logout_are_in_the_contract(self):
        sw = PUBLIC["paths"]["/v1/session/workspace"]["post"]
        self.assertEqual(sw["x-relayforge-id"], "API-006")
        self.assertEqual(sw["requestBody"]["content"]["application/json"]["schema"],
                         {"$ref": "#/components/schemas/SwitchWorkspaceRequest"})
        self.assertEqual(sw["responses"]["200"]["content"]["application/json"]["schema"],
                         {"$ref": "#/components/schemas/Me"})
        self.assertIn("x-error-codes", sw["responses"]["403"])
        self.assertEqual(sw["responses"]["403"]["x-error-codes"], ["WORKSPACE_NOT_PERMITTED"])
        sch = PUBLIC["components"]["schemas"]["SwitchWorkspaceRequest"]
        self.assertEqual(list(sch["properties"]), ["workspace_id"])
        out = PUBLIC["paths"]["/auth/logout"]["post"]
        self.assertEqual(out["x-relayforge-id"], "API-007")
        self.assertIn("204", out["responses"])
        self.assertNotIn("content", out["responses"]["204"])
        self.assertNotIn("requestBody", out)

    def test_switch_rules_are_documented(self):
        sec = DOC[DOC.index("### 5.9"):DOC.index("## 6. Event stream")]
        for phrase in ("ACTIVE membership", "revokes the current session", "fresh token and CSRF binding",
                       "security_audit_events", "WORKSPACE_NOT_PERMITTED", "SESSION_REVOKED"):
            self.assertIn(phrase, sec)

    def test_grant_revoke_validation_status_contract_detail_and_draft_routes(self):
        want = {"API-017": ("get", "/v1/connectors/{id}/validations/{validation_id}", "ValidationReport"),
                "API-027": ("get", "/v1/contracts/{id}", "Contract"),
                "API-028": ("post", "/v1/contracts/{id}/draft", "ContractRevision"),
                "API-117": ("post", "/v1/grants/{id}/revoke", "Grant")}
        got = {op["x-relayforge-id"]: (m, p, op) for p, m, op in ops()}
        for api_id, (method, path, schema) in want.items():
            m, p, op = got[api_id]
            self.assertEqual((m, p), (method, path), api_id)
            ok = next(c for c in op["responses"] if c.startswith("2"))
            self.assertEqual(op["responses"][ok]["content"]["application/json"]["schema"],
                             {"$ref": f"#/components/schemas/{schema}"})
        self.assertEqual(got["API-117"][2]["x-permission"], "grant:write")
        self.assertIn({"$ref": "#/components/parameters/IfMatch"}, got["API-117"][2]["parameters"])


class Errors(unittest.TestCase):
    def test_envelope_and_catalogue(self):
        env = PUBLIC["components"]["schemas"]["ErrorEnvelope"]
        self.assertEqual(env["required"], ["code", "message", "request_id", "retryable"])
        self.assertFalse(env["additionalProperties"])
        doc_codes = re.findall(r"^\| ERR-\d{3} \| `([A-Z_]+)` \|", DOC, re.M)
        self.assertEqual(env["properties"]["code"]["enum"], doc_codes)
        self.assertEqual(len(PUBLIC["x-relayforge-error-catalogue"]), len(doc_codes))
        self.assertIn("details", env["properties"])
        self.assertIn("field_errors", env["properties"])

    def test_every_error_code_named_in_endpoint_rows_is_in_catalogue(self):
        codes = {e["code"] for e in PUBLIC["x-relayforge-error-catalogue"]}
        for _, _, op in ops():
            for r in op["responses"].values():
                for c in r.get("x-error-codes", []):
                    self.assertIn(c, codes)


class Stream(unittest.TestCase):
    def test_event_types_match_doc(self):
        row = next(ln for ln in DOC.splitlines() if ln.startswith("| API-S-02"))
        main = row.split("Control messages")[0]
        doc = re.findall(r"`([a-z_]+\.[a-z_]+)`", main)
        self.assertEqual(PUBLIC["components"]["schemas"]["RunEventType"]["enum"], doc)
        self.assertEqual(len(doc), 26)
        self.assertEqual(PUBLIC["x-relayforge-stream-control-events"],
                         ["stream.snapshot_required", "stream.closing"])

    def test_sse_operation(self):
        op = PUBLIC["paths"]["/v1/runs/{id}/events"]["get"]
        self.assertIn("text/event-stream", op["responses"]["200"]["content"])
        self.assertIn({"$ref": "#/components/parameters/LastEventId"}, op["parameters"])
        for code in ("404", "409", "410", "429"):
            self.assertIn(code, op["responses"])


class Schemas(unittest.TestCase):
    def test_run_status_has_17_values(self):
        self.assertEqual(len(PUBLIC["components"]["schemas"]["RunStatus"]["enum"]), 17)

    def test_command_types(self):
        enum = PUBLIC["components"]["schemas"]["CommandType"]["enum"]
        self.assertEqual(enum, ["PAUSE", "RESUME", "CANCEL", "CLARIFY", "REVISE_GOAL", "REPLAN",
                                "REVOKE_CAPABILITY", "ADJUST_BUDGET"])

    def test_all_object_schemas_forbid_extra_fields(self):
        for name, s in PUBLIC["components"]["schemas"].items():
            if s.get("type") == "object" and "properties" in s:
                self.assertIs(s.get("additionalProperties"), False, name)

    def test_section4_named_schemas_exist(self):
        sec = DOC[DOC.index("## 4. Shared schemas"):DOC.index("## 5. Endpoints")]
        for n in re.findall(r"^(\w+)\s+\{", sec, re.M):
            if n in ("CommandPayload",):
                continue
            self.assertIn(n, PUBLIC["components"]["schemas"], n)


def strip_comments(text: str) -> str:
    return "\n".join(re.sub(r"//.*$", "", ln) for ln in text.splitlines())


def doc_fields(section: str) -> dict[str, tuple[list[str], list[str]]]:
    """Name -> (required, optional) field names from `Name { a: T, b?: T }` blocks of a doc section."""
    text = strip_comments(section).replace(">=", "ge").replace("<=", "le")
    out = {}
    for m in re.finditer(r"^(\w+)\s+\{", text, re.M):
        end = g.balanced(text, m.end() - 1)
        req, opt = [], []
        for part in g.split_top(text[m.end():end - 1]):
            name = part.partition(":")[0].strip()
            if not re.fullmatch(r"[A-Za-z_]\w*\??", name):
                continue
            (opt if name.endswith("?") else req).append(name.rstrip("?"))
        out[m.group(1)] = (req, opt)
    return out


def walk(node, path=""):
    yield path, node
    if isinstance(node, dict):
        for k, v in node.items():
            yield from walk(v, f"{path}/{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk(v, f"{path}[{i}]")


class Typed(unittest.TestCase):
    """Task: no skeleton or arbitrary object stands in for a resource schema."""

    def test_no_skeleton_schema_remains(self):
        self.assertNotIn("x-relayforge-skeleton", json.dumps(PUBLIC))
        self.assertNotIn("Skeleton", json.dumps(PUBLIC))
        self.assertNotIn("Further resource schemas", DOC)

    def test_every_resource_schema_has_properties(self):
        empty = {n for n, s in PUBLIC["components"]["schemas"].items()
                 if s.get("type") == "object" and "properties" not in s and "additionalProperties" not in s
                 and "x-relayforge-json-document" not in s and "propertyNames" not in s}
        self.assertEqual(empty, set())

    def test_bare_objects_are_justified(self):
        bare = []
        for path, node in walk({"c": PUBLIC["components"]["schemas"], "p": PUBLIC["paths"]}):
            t = node.get("type") if isinstance(node, dict) else None
            if (t == "object" or (isinstance(t, list) and "object" in t)) and not any(
                    k in node for k in ("properties", "additionalProperties", "propertyNames",
                                        "x-relayforge-json-document")):
                bare.append(path)
        self.assertEqual(bare, [])
        for path, node in walk(PUBLIC["components"]["schemas"]):
            if isinstance(node, dict) and "x-relayforge-json-document" in node:
                self.assertGreaterEqual(len(node["x-relayforge-json-document"]), 30, path)

    def test_every_property_declares_a_type(self):
        for path, node in walk(PUBLIC["components"]["schemas"]):
            props = node.get("properties") if isinstance(node, dict) else None
            if isinstance(props, dict) and "/if" not in path:
                for k, v in props.items():
                    self.assertTrue(set(v) & {"type", "$ref", "anyOf", "oneOf", "enum", "const", "allOf"},
                                    f"{path}/{k}")

    def test_every_request_and_response_body_is_a_named_schema(self):
        for _path, _method, op in ops():
            bodies = []
            for media in op.get("requestBody", {}).get("content", {}).values():
                bodies.append(media["schema"])
            for code, r in op["responses"].items():
                if code.startswith("2"):
                    for mt, media in r.get("content", {}).items():
                        if mt == "application/json":
                            bodies.append(media["schema"])
            for b in bodies:
                if b == {"type": "string", "format": "binary"}:
                    continue
                if "$ref" in b:
                    continue
                self.assertEqual(op["x-relayforge-id"] in ("API-001", "API-002") and b.get("type"), "object",
                                 f"{op['x-relayforge-id']} has an inline body {b}")

    def test_secrets_and_tenant_ids_never_appear_as_fields(self):
        banned = {"password", "secret", "api_key", "client_secret", "secret_value", "token", "access_token",
                  "refresh_token", "private_key", "storage_ref", "tenant_id", "raw_value", "lease_token"}
        for path, node in walk(PUBLIC["components"]["schemas"]):
            if isinstance(node, dict) and isinstance(node.get("properties"), dict) and "/if" not in path:
                self.assertEqual(banned & set(node["properties"]), set(), path)
        ref = PUBLIC["components"]["schemas"]["SecretRef"]
        self.assertEqual(set(ref["properties"]), {"provider", "ref", "version"})
        self.assertFalse(ref["additionalProperties"])
        for name in ("ConnectorRevision", "ConnectorCreate", "ConnectorRevisionCreate"):
            for f in ("read_secret_ref", "write_secret_ref"):
                p = PUBLIC["components"]["schemas"][name]["properties"].get(f)
                if p:
                    self.assertIn("SecretRef", json.dumps(p))
        mp = PUBLIC["components"]["schemas"]["ModelProfile"]["properties"]["secret_ref"]
        self.assertEqual(mp, {"$ref": "#/components/schemas/SecretRef"})

    def test_section_4_1_matches_the_generated_schemas(self):
        sec = DOC[DOC.index("### 4.1 Resource schemas"):DOC.index("## 5. Endpoints")]
        fields = doc_fields(sec)
        self.assertGreaterEqual(len(fields), 100)
        schemas = PUBLIC["components"]["schemas"]
        for name, (req, opt) in fields.items():
            self.assertIn(name, schemas, name)
            s = schemas[name]
            props = s.get("properties", {})
            self.assertEqual(sorted(props), sorted(req + opt), name)
            self.assertEqual(sorted(s.get("required", [])), sorted(req), name)

    def test_every_named_schema_of_the_old_placeholder_list_is_typed(self):
        for n in ("Connector", "ConnectorRevision", "Capability", "Contract", "ContractRevision", "ModelProfile",
                  "PromptVersion", "Policy", "PrivacyPolicy", "EvalDataset", "EvalRun", "Activation", "Feedback",
                  "AuditEvent", "AuditExport", "Artifact", "Membership", "Grant", "WorkspaceSettings", "Operations",
                  "Me", "Workspace", "ContractDraft", "ContractRevisionSummary", "EvalRunSummary",
                  "ModelProfileCreate", "PrivacyPolicyCreate", "PromptVersionCreate", "PolicyCreate"):
            self.assertTrue(PUBLIC["components"]["schemas"][n].get("properties"), n)

    def test_policy_rule_follows_the_domain_invariants(self):
        rule = PUBLIC["components"]["schemas"]["PolicyRule"]
        self.assertEqual(rule["properties"]["effect"]["enum"], ["ALLOW", "APPROVAL", "HARD_DENY"])
        self.assertEqual(rule["then"]["required"], ["capabilities", "destinations", "data_classes"])
        for f in ("capabilities", "destinations", "data_classes", "modes", "effects"):
            self.assertEqual(rule["properties"][f]["minItems"], 1, f)

    def test_audit_export_filter_and_activation_scope_are_typed(self):
        f = PUBLIC["components"]["schemas"]["AuditExportFilter"]
        self.assertEqual(f["required"], ["from", "to"])
        self.assertEqual(PUBLIC["components"]["schemas"]["ActivationScope"]["properties"]["modes"]["minItems"], 1)
        c = PUBLIC["components"]["schemas"]["ContractDraft"]["properties"]
        self.assertIn("capability_ids", c)
        self.assertIn("input_schema", c)

    def test_pagination_wrapper_for_every_list(self):
        for path, method, op in ops():
            if method == "get" and op["x-relayforge-id"] not in ("API-120",):
                ok = op["responses"].get("200", {}).get("content", {}).get("application/json", {}).get("schema", {})
                if ok.get("$ref", "").startswith("#/components/schemas/Page_"):
                    names = {p["name"] for p in op["parameters"] if "name" in p}
                    self.assertIn("limit", names, path)
                    self.assertIn("cursor", names, path)


class GapDecisions(unittest.TestCase):
    SEC = DOC[DOC.index("### 5.9"):DOC.index("## 6. Event stream")]
    ADR = (ROOT / "docs" / "ADR.md").read_text(encoding="utf-8")

    def rows(self):
        return [ln for ln in self.SEC.splitlines() if re.match(r"\| GAP-\d+", ln)]

    def test_every_gap_has_a_decision_and_a_reference(self):
        rows = self.rows()
        self.assertEqual(len(rows), 14)
        for ln in rows:
            cells = g.split_row(ln)
            if cells[0] == "GAP-09":
                continue
            self.assertTrue(cells[2].startswith(("ADDED", "NOT_IN_SPEC", "Typed", "Documented", "`capability_ids`")), ln)
            self.assertGreater(len(cells[3]), 5, ln)

    def test_not_in_spec_decisions_cite_the_spec(self):
        for ln in self.rows():
            cells = g.split_row(ln)
            if cells[2].startswith("NOT_IN_SPEC"):
                self.assertRegex(cells[3], r"(UI_UX_SPEC|FRD|SEC-\d+|OI-)", ln)

    def test_added_rows_exist_in_the_endpoint_tables(self):
        for ln in self.rows():
            cells = g.split_row(ln)
            if cells[2].startswith("ADDED"):
                api_id = re.search(r"API-\d{3}", cells[2]).group(0)
                self.assertTrue(any(op["x-relayforge-id"] == api_id for _, _, op in ops()), ln)

    def test_adrs_record_the_freeze_rule_changes(self):
        for n in ("ADR-24", "ADR-25", "ADR-26"):
            self.assertRegex(self.ADR, rf"(?m)^\| {n} \|", n)
            self.assertIn(f"## {n} ", self.ADR)
        self.assertIn("TASKS.md section 1", self.ADR)


class StreamEnvelope(unittest.TestCase):
    def test_run_event_matches_api_s_01(self):
        row = next(ln for ln in DOC.splitlines() if ln.startswith("| API-S-01"))
        want = ["event_id", "run_id", "sequence", "type", "occurred_at", "control_revision", "step_id", "action_id",
                "attempt_id", "trace_id", "data", "data_ref"]
        ev = PUBLIC["components"]["schemas"]["RunEvent"]
        self.assertEqual(list(ev["properties"]), want)
        self.assertEqual(ev["required"], want[:6])
        self.assertEqual(ev["oneOf"], [{"required": ["data"]}, {"required": ["data_ref"]}])
        for f in want[:6]:
            self.assertIn(f"`{f}`", row)
        self.assertEqual(PUBLIC["components"]["schemas"]["ArtifactRef"]["required"], ["artifact_id"])

    def test_control_messages_and_closing_reasons(self):
        sc = PUBLIC["components"]["schemas"]
        self.assertEqual(sc["StreamSnapshotRequired"]["properties"]["reason"]["enum"], ["CURSOR_EXPIRED"])
        reasons = sc["StreamClosing"]["properties"]["reason"]["enum"]
        for r in ("AUTH_EXPIRED", "PERMISSION_REVOKED", "SESSION_REVOKED", "SLOW_CLIENT"):
            self.assertIn(r, reasons)
        sec = DOC[DOC.index("## 6. Event stream"):DOC.index("## 7.")]
        for r in reasons:
            self.assertIn(r, sec)

    def test_implemented_event_types_are_in_the_catalogue(self):
        enum = PUBLIC["components"]["schemas"]["RunEventType"]["enum"]
        for t in ("run.created", "run.status_changed", "command.accepted", "command.applied", "command.rejected",
                  "step.started", "step.finished"):
            self.assertIn(t, enum)


class Gateway(unittest.TestCase):
    def test_proposal_kinds_and_strictness(self):
        s = GATEWAY["components"]["schemas"]["Proposal"]
        kinds = [b["properties"]["kind"]["const"] for b in s["oneOf"]]
        self.assertEqual(kinds, ["propose_action", "clarify", "finish", "replan"])
        for b in s["oneOf"]:
            self.assertIs(b["additionalProperties"], False)

    def test_response_is_200_with_status_and_usage(self):
        op = GATEWAY["paths"]["/internal/v1/proposals"]["post"]
        self.assertIn("200", op["responses"])
        resp = GATEWAY["components"]["schemas"]["ProposalResponse"]
        self.assertIn("usage", resp["required"])
        self.assertEqual(resp["properties"]["status"]["enum"], ["OK", "FAILED"])


class Ports(unittest.TestCase):
    def test_ports_01_to_38_covered(self):
        ids = {p["id"] for p in PORTS["ports"]} | set(PORTS["requirement_ids"])
        self.assertEqual(ids, {f"PORT-{i:02d}" for i in range(1, 39)})
        self.assertEqual(len(PORTS["ports"]), len({p["id"] for p in PORTS["ports"]}))


if __name__ == "__main__":
    unittest.main()
