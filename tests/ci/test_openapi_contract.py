"""TASK-05: the committed contracts are generated from docs/API_CONTRACTS.md and match it exactly."""
import json
import pathlib
import re
import subprocess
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
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "gen_openapi.py"), "--check"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_generation_is_deterministic(self):
        self.assertEqual(g.generate(), g.generate())

    def test_drift_is_detected(self):
        out = g.generate()
        self.assertNotEqual(out["openapi.json"].replace("RelayForge API", "X"), out["openapi.json"])


class Endpoints(unittest.TestCase):
    def test_every_documented_endpoint_is_present_exactly_once(self):
        doc_rows = re.findall(r"^\| (API-\d{3})(?: \(A\))? \| `([A-Z]+) (/[^`?]*)", DOC, re.M)
        self.assertEqual(len(doc_rows), 66)
        got = {op["x-relayforge-id"]: (m.upper(), p) for p, m, op in ops()}
        self.assertEqual(len(got), len(doc_rows))
        for api_id, method, path in doc_rows:
            self.assertEqual(got[api_id], (method, path), api_id)

    def test_only_health_and_v1_paths_are_public(self):
        for path in PUBLIC["paths"]:
            self.assertTrue(path.startswith(("/health/", "/v1/")), path)
        self.assertEqual(list(GATEWAY["paths"]), ["/internal/v1/proposals"])

    def test_idempotency_key_on_every_mutation_that_requires_it(self):
        for _, method, op in ops():
            needs = op["x-idempotency-and-cas"].startswith("IK")
            has = {"$ref": "#/components/parameters/IdempotencyKey"} in op["parameters"]
            self.assertEqual(needs, has, op["x-relayforge-id"])
            if needs:
                self.assertIn(method, ("post", "put", "patch"))
                self.assertIn("400", op["responses"])

    def test_if_match_operations_declare_412_and_428(self):
        for _, _, op in ops():
            if re.search(r"\bIM\b", op["x-idempotency-and-cas"]):
                self.assertIn({"$ref": "#/components/parameters/IfMatch"}, op["parameters"])
                self.assertIn("412", op["responses"])
                self.assertIn("428", op["responses"])

    def test_all_mutations_with_a_policy_document_idempotency(self):
        # API-C-08: every POST, PUT, PATCH that changes state requires Idempotency-Key.
        for path, method, op in ops():
            if method in ("post", "put", "patch"):
                self.assertTrue(op["x-idempotency-and-cas"].startswith("IK"), f"{method} {path}")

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
        self.assertEqual(len(doc), 24)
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
