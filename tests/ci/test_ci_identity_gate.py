"""FEAT-001 (wave 4): the CI identity pre-flight fails closed and is wired into both stack workflows."""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import unittest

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
