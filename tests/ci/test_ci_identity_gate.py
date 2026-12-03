"""FEAT-001 (wave 4): the CI identity pre-flight fails closed and is wired into both stack workflows."""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from unittest.mock import MagicMock, patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("check_ci_identity", ROOT / "scripts/ci/check_ci_identity.py")
gate = importlib.util.module_from_spec(spec)
sys.modules["check_ci_identity"] = gate
spec.loader.exec_module(gate)

GOOD = json.dumps({"principal": {"id": "p"}, "workspace_id": "w", "roles": ["admin"], "permissions": ["run.read"]})


class EvaluateMeTest(unittest.TestCase):
    def test_full_membership_passes(self):
        self.assertEqual(gate.evaluate_me(200, GOOD), [])

    def test_non_200_fails(self):
        for code in (401, 403, 404, 500):
            self.assertTrue(gate.evaluate_me(code, GOOD))

    def test_missing_roles_or_permissions_fail(self):
        bad = json.dumps({"principal": {"id": "p"}, "workspace_id": "w", "roles": [], "permissions": []})
        out = gate.evaluate_me(200, bad)
        self.assertEqual(len(out), 2)

    def test_garbage_fails(self):
        self.assertTrue(gate.evaluate_me(200, "<html>"))
        self.assertTrue(gate.evaluate_me(200, "[]"))
        self.assertTrue(gate.evaluate_me(200, "{}"))

    def test_form_action_parse(self):
        html = '<form method="post" action="/dex/auth/local/login?back=&amp;state=x">'
        self.assertEqual(
            gate.form_action(html, "http://localhost:8080/dex/auth"),
            "http://localhost:8080/dex/auth/local/login?back=&state=x",
        )
        self.assertIsNone(gate.form_action("<p>none</p>", "http://x"))


class ConnectorRegistrationTest(unittest.TestCase):
    def test_posts_to_the_supported_api_with_only_the_fixture_read_reference(self):
        opener = MagicMock()
        response = BytesIO(b'{"id":"1595dc9d-b78d-4f39-ba37-eb468c6735f3","latest_revision":{"id":"7c087821-c22d-4642-aa9e-07cd595046a4"}}')
        response.status = 201
        opener.open.return_value = response
        cookie = MagicMock(value="fixture-csrf")
        cookie.name = "__Host-rf_csrf"
        with patch.object(gate, "login", return_value=(opener, [cookie])) as login:
            gate.register_example_connector("ci-author@example.test", "fixture-password")
        login.assert_called_once_with(gate.CI_BASE, "ci-author@example.test", "fixture-password", local_dex=True)
        request = opener.open.call_args.args[0]
        self.assertEqual((request.get_method(), request.full_url), ("POST", f"{gate.CI_BASE}/v1/connectors"))
        self.assertEqual(request.get_header("X-csrf-token"), "fixture-csrf")
        self.assertEqual(request.get_header("Origin"), gate.CI_BASE)
        body = json.loads(request.data)
        self.assertEqual(body["network_scopes"], ["example-postgres:5432"])
        self.assertEqual(body["read_secret_ref"], {"provider": "file", "ref": "example_pg_reader"})
        self.assertNotIn("write_secret_ref", body)
        self.assertNotIn(b"fixture-password", request.data)

    def test_validation_requires_passed_report_for_the_exact_revision(self):
        connector = "1595dc9d-b78d-4f39-ba37-eb468c6735f3"
        revision = "7c087821-c22d-4642-aa9e-07cd595046a4"
        report = "246a84df-8fb5-45f9-aab2-f4feb503eb85"
        cookie = MagicMock(value="fixture-csrf")
        cookie.name = "__Host-rf_csrf"
        for subject, accepted in ((revision, True), (connector, False)):
            opener = MagicMock()
            response = BytesIO(json.dumps({"validation_id": report}).encode())
            response.status = 202
            opener.open.side_effect = [
                response,
                BytesIO(json.dumps({"subject_id": subject, "outcome": "PASSED"}).encode()),
            ]
            with patch.object(gate, "login", return_value=(opener, [cookie])):
                if accepted:
                    gate.validate_example_connector("ci-author@example.test", "fixture-password", connector, revision)
                else:
                    with self.assertRaisesRegex(SystemExit, "another revision"):
                        gate.validate_example_connector("ci-author@example.test", "fixture-password", connector, revision)
            request = opener.open.call_args_list[0].args[0]
            self.assertEqual(json.loads(request.data), {"revision_id": revision})
            self.assertEqual(opener.open.call_args_list[1].args[0],
                             f"{gate.CI_BASE}/v1/connectors/{connector}/validations/{report}")

    def test_missing_csrf_stops_before_posting(self):
        opener = MagicMock()
        with patch.object(gate, "login", return_value=(opener, [])), self.assertRaisesRegex(SystemExit, "CSRF"):
            gate.register_example_connector("ci-author@example.test", "fixture-password")
        opener.open.assert_not_called()


class FailClosedTest(unittest.TestCase):
    def run_gate(self, **env):
        e = {k: v for k, v in os.environ.items() if k not in ("E2E_USER", "E2E_PASSWORD")}
        e.update(env)
        return subprocess.run(  # noqa: S603 fixed argv, no untrusted input
            [sys.executable, str(ROOT / "scripts/ci/check_ci_identity.py"), "--base-url", "http://127.0.0.1:9"],
            capture_output=True, text=True, env=e, check=False,
        )

    def test_missing_credentials_fail(self):
        self.assertEqual(self.run_gate().returncode, 2)

    def test_unreachable_stack_fails_without_leaking_password(self):
        r = self.run_gate(E2E_USER="u@example.test", E2E_PASSWORD="s3cret-value")  # noqa: S106 synthetic test value
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("s3cret-value", r.stdout + r.stderr)


class DexConfigTest(unittest.TestCase):
    """Root cause of the 401 on /v1/me: Dex stopped every login on its approval page, so the callback never ran."""

    def test_ci_dex_config_skips_the_approval_screen(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(  # noqa: S603 S607 fixed argv, no untrusted input
                ["bash", str(ROOT / "scripts/ci/make_ci_secrets.sh")],  # noqa: S607
                cwd=tmp, check=True, capture_output=True,
            )
            cfg = pathlib.Path(tmp, ".ci-secrets/dex_config.yaml").read_text()
        self.assertRegex(cfg, r"(?m)^oauth2:\n  skipApprovalScreen: true$")
        self.assertIn("redirectURIs", cfg)


class FakeGateway(BaseHTTPRequestHandler):
    """Plays the gateway: login redirect, a password form, then whatever `mode` says the form post leads to."""

    mode = "approval"

    def log_message(self, *args):
        pass

    def reply(self, status, body=b"", headers=()):
        self.send_response(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.path == "/auth/login":
            self.reply(302, headers=[("Location", "/dex/auth/local/login"),
                                     ("Set-Cookie", "__Host-rf_login=x; Path=/; Secure")])
        elif self.path == "/dex/auth/local/login":
            self.reply(200, b'<form method="post" action="/dex/auth/local/login?s=1">')
        elif self.path == "/dex/approval":
            self.reply(200, b"<html>Grant Access</html>")
        elif self.path == "/auth/callback":
            body = b'{"code":"AUTH_INVALID","message":"x","request_id":"r","retryable":false}'
            self.reply(401, body, [("Content-Type", "application/json")])
        else:
            self.reply(404)

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        target = "/dex/approval" if self.mode == "approval" else "/auth/callback"
        self.reply(303, headers=[("Location", target)])


class LoginDiagnosticsTest(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), FakeGateway)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def failure(self, mode):
        FakeGateway.mode = mode
        with self.assertRaises(SystemExit) as ctx:
            gate.login_and_me(self.base, "u@example.test", "pw-value")  # noqa: S106 synthetic
        return str(ctx.exception)

    def test_stopping_on_the_identity_provider_page_fails(self):
        msg = self.failure("approval")
        self.assertIn("/dex/approval", msg)
        self.assertIn("never reached the callback", msg)

    def test_callback_error_reports_status_and_code_only(self):
        msg = self.failure("callback")
        self.assertEqual(msg, "login failed: /auth/callback returned HTTP 401, error code AUTH_INVALID")
        self.assertNotIn("pw-value", msg)

    def test_callback_failure_ignores_unsafe_code_values(self):
        self.assertIn("error code none", gate.callback_failure(500, "http://h/auth/callback", '{"code":"a b <x>"}'))
        self.assertIn("error code none", gate.callback_failure(502, "http://h/auth/callback", "<html>"))


class WorkflowWiringTest(unittest.TestCase):
    def text(self, name):
        return (ROOT / ".github/workflows" / name).read_text()

    def test_browser_preflight_precedes_playwright_and_is_mandatory(self):
        block = self.text("ci-browser.yml").split("\n  e2e:\n", 1)[1]
        pre = block.index("check_ci_identity.py")
        self.assertLess(block.index("compose_up.py"), pre)
        self.assertLess(pre, block.index("npx playwright test"))
        step = block[block.rindex("      - name:", 0, pre):block.index("      - ", pre)]
        for forbidden in ("continue-on-error", "if:", "|| true", "|| echo"):
            self.assertNotIn(forbidden, step)

    def test_integration_preflight_follows_stack_start(self):
        t = self.text("ci-integration.yml").split("\n  integration:\n", 1)[1].split("\n  examples:", 1)[0]
        self.assertIn("make_dex_identity.py", t)
        self.assertLess(t.index("compose_up.py"), t.index("check_ci_identity.py"))
        self.assertLess(t.index("check_ci_identity.py"), t.index("pytest ../tests/integration/stack"))

    def test_no_soft_ready_flags(self):
        for name in ("ci-browser.yml", "ci-integration.yml"):
            t = self.text(name)
            self.assertNotIn("APP_READY", t)
            self.assertNotIn("HAS_LOGIN", t)

    def test_no_adhoc_privileged_sql_in_ci_scripts(self):
        for p in (ROOT / "scripts/ci").glob("*.py"):
            self.assertNotRegex(p.read_text(), r"INSERT INTO (principals|memberships|tenants)", p.name)


if __name__ == "__main__":
    unittest.main()
