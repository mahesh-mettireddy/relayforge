"""Token calibration harness (SPK-07, TASK-12): exit codes and honesty of the evidence file.

TEST-ONLY stub: a local HTTP server that answers like the gateway, so the harness logic runs without a
provider. Its numbers are made up for the test and never reach docs/evidence. A real measurement exists only
from a trusted ci-eval run.
"""

import importlib.util
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("calibrate", ROOT / "scripts" / "eval" / "token_calibration" / "calibrate.py")
assert _spec and _spec.loader
cal = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cal)


def _stub(credential: str, report_usage: bool) -> HTTPServer:
    class H(BaseHTTPRequestHandler):
        def _send(self, doc: dict) -> None:
            raw = json.dumps(doc).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            self._send({"status": "ok", "provider_credential": credential})

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            size = sum(len(s["text"]) for s in body["context"]["sections"]) + len(json.dumps(body["context"]["allowed_capabilities"]))
            count = {"state": "ACTUAL", "value": 100 + size // 2} if report_usage else {"state": "UNKNOWN", "value": None}
            self._send({"request_id": body["request_id"], "status": "FAILED", "proposal": None,
                        "failure": {"code": "MODEL_OUTPUT_INVALID", "retryable": False, "safe_message": "m"},
                        "usage": {"input_tokens": count, "output_tokens": {"state": "UNKNOWN", "value": None}},
                        "provider": {"model_id_reported": "stub-model"}})

        def log_message(self, *a: object) -> None:
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class CalibrationTest(unittest.TestCase):
    def run_against(self, credential: str, report_usage: bool) -> tuple[int, str]:
        srv = _stub(credential, report_usage)
        try:
            with tempfile.TemporaryDirectory() as d:
                secret, out = Path(d) / "s", Path(d) / "out.md"
                secret.write_bytes(bytes(range(48)))
                code = cal.main(["--gateway-url", f"http://127.0.0.1:{srv.server_port}", "--token-secret-file", str(secret), "--out", str(out)])
                return code, out.read_text(encoding="utf-8")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_no_gateway_is_blocked_never_success(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "out.md"
            self.assertEqual(cal.main(["--out", str(out)]), 2)
            text = out.read_text(encoding="utf-8")
        self.assertIn("**BLOCKED**", text)
        self.assertNotIn("| Sample |", text)  # no figure without a provider

    def test_a_gateway_without_a_credential_is_blocked(self) -> None:
        code, text = self.run_against("absent", True)
        self.assertEqual(code, 2)
        self.assertIn("RELAYFORGE_MODEL_API_KEY absent", text)

    def test_unreported_usage_is_incomplete_and_stays_unknown(self) -> None:
        code, text = self.run_against("configured", False)
        self.assertEqual(code, 1)
        self.assertIn("**INCOMPLETE**", text)
        self.assertIn("UNKNOWN", text)

    def test_reported_usage_is_compared_with_the_existing_estimator(self) -> None:
        code, text = self.run_against("configured", True)
        self.assertEqual(code, 0)
        self.assertIn("**MEASURED**", text)
        for category in ("structured_json", "multilingual", "tool_schemas"):
            self.assertIn(category, text)
        self.assertIn("RF_UTF8_BYTES_DIV3_V1", text)

    def test_the_estimate_is_the_backend_estimator(self) -> None:
        self.assertEqual(cal.estimate("abcd"), 2)  # ceil(4 bytes / 3)
        self.assertEqual(cal.estimate("₹"), 1)  # 3 UTF-8 bytes


_spk = importlib.util.spec_from_file_location("spk01", ROOT / "scripts" / "eval" / "spk01_proposal.py")
assert _spk and _spk.loader
spk01 = importlib.util.module_from_spec(_spk)
_spk.loader.exec_module(spk01)


def _spk_stub(answer: dict) -> HTTPServer:
    state = {"called": False}

    class H(BaseHTTPRequestHandler):
        def _send(self, doc: dict) -> None:
            raw = json.dumps(doc).encode()
            self.send_response(200)
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            self._send({"provider_credential": "configured", "provider_availability": "available" if state["called"] else "unknown"})

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["content-length"]))
            state["called"] = True
            self._send(answer)

        def log_message(self, *a: object) -> None:
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class Spk01Test(unittest.TestCase):
    def setUp(self) -> None:
        env = self.enterContext(patch.dict(os.environ))
        for name in ("GITHUB_RUN_ID", "GITHUB_SHA", "GITHUB_RUN_ATTEMPT"):
            env.pop(name, None)

    def run_spk(self, answer: dict | None) -> tuple[int, dict]:
        with tempfile.TemporaryDirectory() as d:
            secret, out = Path(d) / "s", Path(d) / "r.json"
            secret.write_bytes(bytes(range(48)))
            if answer is None:
                code = spk01.main(["--out", str(out)])
            else:
                srv = _spk_stub(answer)
                try:
                    code = spk01.main(["--gateway-url", f"http://127.0.0.1:{srv.server_port}", "--token-secret-file", str(secret), "--out", str(out)])
                finally:
                    srv.shutdown()
                    srv.server_close()
            return code, json.loads(out.read_text(encoding="utf-8"))

    def test_without_a_gateway_the_spike_is_blocked(self) -> None:
        self.assertEqual(self.run_spk(None), (2, {"spike": "SPK-01", "status": "BLOCKED"}))

    def test_a_strict_proposal_with_reported_usage_passes(self) -> None:
        actual = {"state": "ACTUAL", "value": 900}
        code, res = self.run_spk({"status": "OK", "proposal": {"kind": "finish"}, "failure": None,
                                  "usage": {"input_tokens": actual, "output_tokens": actual}, "provider": {"model_id_reported": "m"}})
        self.assertEqual((code, res["status"]), (0, "PASSED"))

    def test_a_typed_failure_or_unknown_usage_fails(self) -> None:
        unknown = {"state": "UNKNOWN", "value": None}
        code, res = self.run_spk({"status": "FAILED", "proposal": None, "failure": {"code": "MODEL_OUTPUT_INVALID"},
                                  "usage": {"input_tokens": unknown, "output_tokens": unknown}, "provider": {"model_id_reported": None}})
        self.assertEqual((code, res["status"], res["failure_code"]), (1, "FAILED", "MODEL_OUTPUT_INVALID"))

    def test_ci_evidence_records_build_and_run_for_a_blocked_probe(self) -> None:
        with patch.dict(os.environ, GITHUB_SHA="a" * 40, GITHUB_RUN_ID="42", GITHUB_RUN_ATTEMPT="2"):
            code, result = self.run_spk(None)
        self.assertEqual(code, 2)
        self.assertEqual(result, {
            "spike": "SPK-01",
            "status": "BLOCKED",
            "build_sha": "a" * 40,
            "run_id": "42",
            "run_attempt": "2",
            "provider": "google",
        })

    def test_ci_evidence_requires_a_sanitized_provider_reported_model(self) -> None:
        actual = {"state": "ACTUAL", "value": 900}
        with patch.dict(os.environ, GITHUB_SHA="a" * 40, GITHUB_RUN_ID="42", GITHUB_RUN_ATTEMPT="2"):
            for model, expected_code, expected_model in (
                ("gemini-2.5-flash-lite", 0, "gemini-2.5-flash-lite"),
                ("m", 1, None),
                ("gemini-2.5-flash-lite\nfixture", 1, None),
                (None, 1, None),
            ):
                with self.subTest(model=model):
                    code, result = self.run_spk({
                        "status": "OK",
                        "proposal": {"kind": "finish"},
                        "failure": None,
                        "usage": {"input_tokens": actual, "output_tokens": actual},
                        "provider": {"model_id_reported": model},
                    })
                    self.assertEqual(code, expected_code)
                    self.assertEqual(result["status"], "PASSED" if expected_code == 0 else "FAILED")
                    self.assertEqual(result["model_id_reported"], expected_model)
                    self.assertEqual(result["checks"]["model_id_reported"], expected_model is not None)


if __name__ == "__main__":
    unittest.main()
