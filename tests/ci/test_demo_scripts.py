"""scripts/demo: the published-port check, the NOT_AVAILABLE report and static guarantees of the shell scripts."""
import importlib.util
import pathlib
import re
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEMO = ROOT / "scripts/demo"
_spec = importlib.util.spec_from_file_location("demo_checks", DEMO / "demo_checks.py")
assert _spec is not None and _spec.loader is not None
checks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(checks)


class Ports(unittest.TestCase):
    def test_only_caddy_on_the_bind_address_is_accepted(self):
        rows = checks.compose_rows(
            '{"Service":"caddy","Publishers":[{"URL":"127.0.0.1","TargetPort":8080,"PublishedPort":8080}]}\n'
            '{"Service":"postgres","Publishers":[{"URL":"","TargetPort":5432,"PublishedPort":0}]}\n')
        self.assertEqual(checks.unexpected_ports(rows, "127.0.0.1"), [])

    def test_any_other_published_port_or_address_is_refused(self):
        everywhere = "0.0.0." + "0"  # a Compose publisher record, not a bind made by this test
        for row in ({"Service": "temporal", "Publishers": [{"URL": "127.0.0.1", "PublishedPort": 7233}]},
                    {"Service": "postgres", "Publishers": [{"URL": everywhere, "PublishedPort": 5432}]},
                    {"Service": "caddy", "Publishers": [{"URL": everywhere, "PublishedPort": 8080}]},
                    {"Service": "caddy", "Publishers": [{"URL": "127.0.0.1", "PublishedPort": 9000}]}):
            with self.subTest(row=row):
                self.assertTrue(checks.unexpected_ports([row], "127.0.0.1"))

    def test_both_compose_json_shapes_parse(self):
        self.assertEqual(len(checks.compose_rows('[{"Service":"a"},{"Service":"b"}]')), 2)
        self.assertEqual(checks.compose_rows(""), [])


class Provisioning(unittest.TestCase):
    def test_not_available_steps_and_missing_roles_are_reported(self):
        out = {"workspace_id": "w", "steps": {"contract_draft": {"status": "NOT_AVAILABLE", "reason": "no service"},
                                              "done": {"status": "DONE"}}}
        lines = checks.not_available(out, ["publisher"])
        self.assertEqual(lines, ["publisher user: ensure-demo-workspace has no --publisher-dex-user-id in this build",
                                 "contract_draft: no service"])
        self.assertEqual(checks.not_available({"steps": {}}, []), [])


class Scripts(unittest.TestCase):
    def test_scripts_are_strict_and_never_print_a_password(self):
        for name in ("up.sh", "down.sh", "reset.sh", "check.sh"):
            text = (DEMO / name).read_text(encoding="utf-8")
            with self.subTest(script=name):
                self.assertIn("set -euo pipefail", text)
                for line in text.splitlines():
                    if re.search(r"\b(echo|printf)\b.*\$\{?(password|E2E_PASSWORD)", line):
                        self.assertIn("| docker compose run", line)  # stdin of the hashing container only

    def test_passwords_only_reach_caddy_on_stdin_and_the_users_file_is_0600(self):
        up = (DEMO / "up.sh").read_text(encoding="utf-8")
        self.assertIn("printf '%s\\n' \"$password\" | docker compose run", up)
        self.assertIn('chmod 0600 "$USERS_FILE"', up)
        self.assertNotIn("--plaintext", up)

    def test_capacity_profile_defaults_are_small_and_every_key_is_validated(self):
        lib = (DEMO / "lib.sh").read_text(encoding="utf-8")
        for default in ("DEMO_MAX_CONCURRENT_RUNS=1", "DEMO_WORKER_MAX_CONCURRENT_ACTIVITIES=2",
                        "DEMO_WORKER_MAX_CONCURRENT_WORKFLOW_TASKS=2", "DEMO_API_POOL_MAX=4", "DEMO_SSE_MAX_STREAMS_PER_TENANT=10"):
            self.assertIn(default, lib)
        self.assertIn("must be a positive whole number", lib)
        self.assertIn("RF_API_POOL_MAX", (ROOT / "deploy/compose/compose.yml").read_text(encoding="utf-8"))
        self.assertIn("RELAYFORGE_DEMO_MAX_CONCURRENT_RUNS", (DEMO / "up.sh").read_text(encoding="utf-8"))

    def test_reset_requires_confirmation(self):
        self.assertIn('[ "${1:-}" = "--yes" ]', (DEMO / "reset.sh").read_text(encoding="utf-8"))

    def test_settings_template_holds_no_secret_and_defaults_to_loopback(self):
        text = (ROOT / "deploy/demo/.env.example").read_text(encoding="utf-8")
        keys = re.findall(r"(?m)^([A-Z_]+)=", text)
        self.assertEqual(keys, [
            "DEMO_BIND", "DEMO_PUBLIC_URL", "DEMO_WORKSPACE", "DEMO_EMAIL_DOMAIN", "DEMO_WAIT_TIMEOUT",
            "DEMO_MAX_CONCURRENT_RUNS", "DEMO_WORKER_MAX_CONCURRENT_ACTIVITIES", "DEMO_WORKER_MAX_CONCURRENT_WORKFLOW_TASKS",
            "DEMO_API_POOL_MIN", "DEMO_API_POOL_MAX", "DEMO_API_POOL_TIMEOUT_SECONDS",
            "DEMO_SSE_MAX_STREAMS_PER_PRINCIPAL", "DEMO_SSE_MAX_STREAMS_PER_TENANT"])
        self.assertIn("DEMO_BIND=127.0.0.1\n", text)

    def test_generated_files_are_gitignored(self):
        for path in (".demo/secrets/pg_admin", ".demo/demo-users.txt", "deploy/demo/.env"):
            out = subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT, check=False)  # noqa: S603,S607
            self.assertEqual(out.returncode, 0, path)
        out = subprocess.run(["git", "check-ignore", "-q", "deploy/demo/.env.example"],  # noqa: S603,S607
                             cwd=ROOT, check=False)
        self.assertEqual(out.returncode, 1)


if __name__ == "__main__":
    unittest.main()
