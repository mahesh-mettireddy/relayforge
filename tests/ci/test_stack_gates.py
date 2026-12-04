"""FEAT-002: stack verification, Playwright JUnit gate, Dex test identity and workflow wiring."""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


verify_stack = load("verify_stack", "scripts/ci/verify_stack.py")
pw_junit = load("check_playwright_junit", "scripts/ci/check_playwright_junit.py")
dex_identity = load("make_dex_identity", "scripts/ci/make_dex_identity.py")
compose_up = load("compose_up_gate", "scripts/ci/compose_up.py")

UP = {"State": "running", "Health": "healthy", "ExitCode": 0}


class VerifyStackTest(unittest.TestCase):
    def rows(self, **over):
        base = {"api": UP, "migrate": {"State": "exited", "Health": "", "ExitCode": 0}}
        base.update(over)
        return [{"Service": k, **v} for k, v in base.items()]

    def test_good_stack_has_no_findings(self):
        self.assertEqual(verify_stack.evaluate(self.rows(), ["api"], ["migrate"]), [])

    def test_absent_required_service_fails(self):
        self.assertIn("frontend", verify_stack.evaluate(self.rows(), ["api", "frontend"], [])[0])

    def test_unhealthy_and_stopped_fail(self):
        self.assertTrue(verify_stack.evaluate(self.rows(api={"State": "running", "Health": "starting", "ExitCode": 0}), ["api"], []))
        self.assertTrue(verify_stack.evaluate(self.rows(api={"State": "exited", "Health": "", "ExitCode": 1}), ["api"], []))

    def test_running_service_without_healthcheck_is_ok(self):
        self.assertEqual(verify_stack.evaluate(self.rows(api={"State": "running", "Health": "", "ExitCode": 0}), ["api"], []), [])

    def test_oneshot_must_exit_zero(self):
        bad = self.rows(migrate={"State": "exited", "Health": "", "ExitCode": 3})
        self.assertTrue(verify_stack.evaluate(bad, [], ["migrate"]))
        running = self.rows(migrate={"State": "running", "Health": "", "ExitCode": 0})
        self.assertTrue(verify_stack.evaluate(running, [], ["migrate"]))

    def test_parse_array_and_lines(self):
        row = {"Service": "api", "State": "running"}
        self.assertEqual(verify_stack.parse_ps(json.dumps([row])), [row])
        self.assertEqual(verify_stack.parse_ps(json.dumps(row) + "\n" + json.dumps(row)), [row, row])
        self.assertEqual(verify_stack.parse_ps(""), [])


def junit(*cases):
    body = "".join(
        f'<testcase classname="{c}" name="{n}">{extra}</testcase>' for c, n, extra in cases
    )
    return ET.fromstring(f"<testsuites><testsuite>{body}</testsuite></testsuites>")  # noqa: S314


class PlaywrightJunitTest(unittest.TestCase):
    REQ = ["stack", "stack-auth"]

    def test_zero_tests_fails(self):
        self.assertEqual(pw_junit.evaluate(junit(), self.REQ), ["zero tests ran"])

    def test_both_projects_pass(self):
        root = junit(("[stack] › a.spec.ts", "x", ""), ("[stack-auth] › auth.session.spec.ts", "y", ""))
        self.assertEqual(pw_junit.evaluate(root, self.REQ), [])

    def test_default_reporter_attributes_projects_by_suite_hostname(self):
        root = ET.fromstring(  # noqa: S314
            '<testsuites tests="2" failures="0" skipped="0" errors="0">'
            '<testsuite name="shared.spec.ts" hostname="stack">'
            '<testcase name="runs" classname="shared.spec.ts"/>'
            '</testsuite><testsuite name="shared.spec.ts" hostname="stack-auth">'
            '<testcase name="runs" classname="shared.spec.ts"/>'
            '</testsuite></testsuites>'
        )
        self.assertEqual(pw_junit.evaluate(root, self.REQ), [])

    def test_title_cannot_override_suite_project(self):
        root = junit(("a.spec.ts", "[stack-auth] misleading title", ""))
        root.find("testsuite").set("hostname", "stack")
        self.assertEqual(
            pw_junit.evaluate(root, self.REQ),
            ["required Playwright project 'stack-auth' executed no tests"],
        )

    def test_missing_required_project_fails(self):
        out = pw_junit.evaluate(junit(("[stack] › a.spec.ts", "x", "")), self.REQ)
        self.assertEqual(out, ["required Playwright project 'stack-auth' executed no tests"])

    def test_skipped_and_failed_fail(self):
        root = junit(("[stack] › a", "x", "<skipped/>"), ("[stack-auth] › b", "y", "<failure/>"))
        out = pw_junit.evaluate(root, self.REQ)
        self.assertTrue(any(f.startswith("skipped") for f in out))
        self.assertTrue(any(f.startswith("failed") for f in out))
        self.assertIn("required Playwright project 'stack' executed no tests", out)

    GATED_FILE = "auth.config.spec.ts"
    GATED_TITLE = "activations: Governance shows api_070 records and never invents a validity"

    def manifest(self, **over):
        base = {"gate": "CLOSED", "gated": [{"file": self.GATED_FILE, "title": self.GATED_TITLE}], "gaps": [], "flaky": []}
        base.update(over)
        return base

    def test_gated_skip_is_accepted_only_while_the_gate_is_closed(self):
        root = junit((f"[stack-auth] › {self.GATED_FILE}", self.GATED_TITLE, "<skipped/>"),
                     ("[stack] › a.spec.ts", "x", ""), ("[stack-auth] › auth.session.spec.ts", "y", ""))
        manifest = self.manifest()
        closed = pw_junit.accepted_skips(manifest, True)
        self.assertEqual(pw_junit.evaluate(root, self.REQ, closed), [])
        opened = pw_junit.accepted_skips(manifest, False)
        self.assertTrue(any(f.startswith("skipped") for f in pw_junit.evaluate(root, self.REQ, opened)))

    def test_a_manifest_that_says_closed_cannot_overrule_the_evidence(self):
        self.assertEqual(pw_junit.accepted_skips(self.manifest(gate="OPEN"), True), [])

    def test_an_unexplained_skip_still_fails(self):
        root = junit(("[stack-auth] › b", "other test", "<skipped/>"), ("[stack] › a", "x", ""))
        allowed = pw_junit.accepted_skips(self.manifest(), True)
        self.assertTrue(any(f.startswith("skipped") for f in pw_junit.evaluate(root, self.REQ, allowed)))

    def test_n01_a_gated_entry_outside_the_registry_is_a_finding_and_excuses_no_skip(self):
        hidden = {"file": "auth.a11y.spec.ts", "title": "mission control has no axe violations"}
        manifest = self.manifest(gated=[hidden])
        self.assertEqual(pw_junit.accepted_skips(manifest, True), [])
        self.assertTrue(any("not registered" in f for f in pw_junit.manifest_findings(manifest)))
        root = junit(("[stack-auth] › auth.a11y.spec.ts", hidden["title"], "<skipped/>"), ("[stack] › a", "x", ""))
        self.assertTrue(any(f.startswith("skipped") for f in pw_junit.evaluate(root, self.REQ, [])))

    def test_n01_a_registered_title_in_a_different_file_is_not_excused(self):
        root = junit(("[stack-auth] › auth.a11y.spec.ts", self.GATED_TITLE, "<skipped/>"), ("[stack] › a", "x", ""))
        allowed = pw_junit.accepted_skips(self.manifest(), True)
        self.assertTrue(any(f.startswith("skipped") for f in pw_junit.evaluate(root, self.REQ, allowed)))
        wrong_file = self.manifest(gated=[{"file": "auth.a11y.spec.ts", "title": self.GATED_TITLE}])
        self.assertTrue(pw_junit.manifest_findings(wrong_file))

    def test_n01_the_committed_manifest_shape_is_accepted(self):
        self.assertEqual(pw_junit.manifest_findings(self.manifest()), [])

    def test_n01_every_registered_task_is_l2_in_tasks_md_and_every_title_exists(self):
        import re
        registry = json.loads((ROOT / "frontend/e2e/support/tiers.json").read_text())["gated"]
        tiers = dict(re.findall(r"^\| (TASK-\d+) \|.*?\| (L[123]) \|", (ROOT / "docs/TASKS.md").read_text(), re.M))
        self.assertTrue(registry)
        for entry in registry:
            self.assertTrue(entry["tasks"], entry)
            for task in entry["tasks"]:
                self.assertEqual(tiers.get(task), "L2", f"{task} for {entry['title']} is not an L2 task in docs/TASKS.md")
            source = (ROOT / "frontend/e2e/stack" / entry["file"]).read_text()
            self.assertIn(json.dumps(entry["title"], ensure_ascii=False), source)

    def test_n01_every_gateL2_call_sits_in_a_registered_spec(self):
        import re
        registry = {(g["file"], g["title"]) for g in json.loads((ROOT / "frontend/e2e/support/tiers.json").read_text())["gated"]}
        found = set()
        for path in (ROOT / "frontend/e2e/stack").glob("*.spec.ts"):
            for m in re.finditer(r'test\((".*?"),\s*async[^\n]*\n\s*gateL2\(', path.read_text()):
                found.add((path.name, json.loads(m.group(1))))
            self.assertEqual(path.read_text().count("gateL2("), sum(1 for f, _ in found if f == path.name), path.name)
        self.assertEqual(found, registry)

    def test_n02_a_flaky_test_is_a_finding(self):
        findings = pw_junit.manifest_findings(self.manifest(flaky=[{"file": "auth.a11y.spec.ts", "title": "t", "tier": "L1"}]))
        self.assertEqual(len(findings), 1)
        self.assertIn("flaky", findings[0])

    def test_gate_reader_reports_the_committed_closed_gate_and_an_open_one(self):
        self.assertTrue(pw_junit.write_gate_closed(str(ROOT)))
        with tempfile.TemporaryDirectory() as directory:
            tmp = pathlib.Path(directory)
            for rel in ("scripts/ci/check_write_gate.py", "backend/src/relayforge/forge/write_gate.py"):
                (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
                (tmp / rel).write_text((ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
            evidence = tmp / "docs/evidence/status_overrides.csv"
            evidence.parent.mkdir(parents=True)
            # Evidence is run-url|commit-sha|job|tests and must list the row's own test (B2-08).
            rows = "".join(f"{t},VERIFIED,https://github.com/o/r/actions/runs/1|{'a' * 40}|stack|{t}\n"
                           for t in ("T09", "T12", "T13", "T14", "T16", "T17", "T22"))
            evidence.write_text("ID,status,evidence\n" + rows, encoding="utf-8")
            self.assertFalse(pw_junit.write_gate_closed(str(tmp)))
        with tempfile.TemporaryDirectory() as directory:
            self.assertFalse(pw_junit.write_gate_closed(directory), "an unreadable gate must not excuse a skip")

    def test_project_in_test_name(self):
        self.assertEqual(pw_junit.project_of("a.spec.ts", "[stack-auth] › t"), "stack-auth")

    def test_failed_junit_is_sanitized_before_upload_and_annotation(self):
        with tempfile.TemporaryDirectory() as directory:
            report = pathlib.Path(directory, "raw.xml")
            output = pathlib.Path(directory, "clean.xml")
            report.write_text(
                '<testsuites><testsuite hostname="stack"><testcase name="synthetic&amp;value">'
                '<failure>PGPASSWORD=fixture-db Secret log</failure>'
                '<system-out>Cookie: fixture-cookie</system-out></testcase></testsuite></testsuites>',
                encoding="utf-8",
            )
            result = subprocess.run(  # noqa: S603 (fixed command and temporary fixture paths)
                [
                    sys.executable, str(ROOT / "scripts/ci/check_playwright_junit.py"),
                    str(report), "--scrub-env", "TEST_PASSWORD", "--out", str(output),
                ],
                check=False, capture_output=True, text=True,
                env={**os.environ, "TEST_PASSWORD": "synthetic&value"},
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("failed:", result.stdout)
            safe = output.read_text(encoding="utf-8")
            ET.fromstring(safe)  # noqa: S314 (generated test report)
            for marker in ("fixture-db", "fixture-cookie", "synthetic&amp;value", "synthetic&value"):
                self.assertNotIn(marker, safe + result.stdout)

    def test_service_log_redaction_removes_known_password_and_preserves_other_lines(self):
        with tempfile.TemporaryDirectory() as directory:
            log = pathlib.Path(directory, "service.log")
            log.write_text("server started\nsubmitted fixture-pass\n", encoding="utf-8")
            result = subprocess.run(  # noqa: S603 (fixed command and temporary fixture path)
                [sys.executable, str(ROOT / "scripts/ci/redact_logs.py"), "--scrub-env", "TEST_PASSWORD", str(log)],
                check=True, capture_output=True, text=True,
                env={**os.environ, "TEST_PASSWORD": "fixture-pass"},
            )
            self.assertEqual(log.read_text(encoding="utf-8"), "server started\nsubmitted [REDACTED]\n")
            self.assertNotIn("fixture-pass", result.stdout + result.stderr)


class DexIdentityTest(unittest.TestCase):
    CONFIG = (
        "issuer: http://localhost:8080/dex\nstorage:\n  type: memory\nweb:\n  http: 0.0.0.0:5556\n"
        "enablePasswordDB: false\nconnectors:\n  - type: mockCallback\n    id: ci-mock\n    name: CI\n"
        "staticClients:\n  - id: relayforge-ci\n    secret: abc\n"
    )

    def test_render_enables_password_db_without_connectors(self):
        out = dex_identity.render(self.CONFIG, "u@example.test", "$2b$10$hash", "id-1")
        self.assertIn("enablePasswordDB: true", out)
        self.assertNotIn("mockCallback", out)
        self.assertIn("staticClients:", out)
        self.assertIn('hash: "$2b$10$hash"', out)

    def test_render_rejects_unexpected_config(self):
        with self.assertRaises(SystemExit):
            dex_identity.render("issuer: x\n", "u", "h", "i")

    def test_hash_is_bcrypt_and_cli_never_prints_the_password(self):
        h = dex_identity.bcrypt_hash("correct horse")
        self.assertTrue(h.startswith("$2"))
        with tempfile.TemporaryDirectory() as d:
            cfg, env = pathlib.Path(d, "dex.yaml"), pathlib.Path(d, "env")
            cfg.write_text(self.CONFIG)
            env.write_text("")
            done = subprocess.run(  # noqa: S603  (interpreter plus a repo script, fixed args)
                [sys.executable, str(ROOT / "scripts/ci/make_dex_identity.py"), "--config", str(cfg), "--github-env", str(env)],
                check=True, capture_output=True, text=True,
            )
            password = dict(line.split("=", 1) for line in env.read_text().splitlines())["E2E_PASSWORD"]
            self.assertGreaterEqual(len(password), 24)
            self.assertIn(f"::add-mask::{password}", done.stdout)
            self.assertNotIn(password, done.stdout.replace(f"::add-mask::{password}", ""))
            self.assertNotIn(password, cfg.read_text())


class ComposeRequireTest(unittest.TestCase):
    def test_missing_required(self):
        model = {"services": {"api": {}, "caddy": {}}}
        self.assertEqual(compose_up.missing_required(model, ["api", "frontend"]), ["frontend"])


class WorkflowWiringTest(unittest.TestCase):
    def text(self, name):
        return (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")

    def block(self, wf, job):
        text = self.text(wf).split(f"\n  {job}:\n", 1)[1]
        nxt = [i for i in (text.find("\n  # "), text.find("\n  examples:"), text.find("\n  shell:")) if i > 0]
        return text[: min(nxt)] if nxt else text

    def test_no_continue_on_error_or_sleep(self):
        for wf, job in (("ci-browser.yml", "e2e"), ("ci-integration.yml", "integration")):
            t = self.block(wf, job)
            self.assertNotIn("continue-on-error", t)
            self.assertNotRegex(t, r"\bsleep\b")

    def test_full_stack_jobs_use_app_and_demo_profiles(self):
        self.assertIn("COMPOSE_PROFILES: app,demo", self.text("ci-browser.yml"))
        self.assertIn("COMPOSE_PROFILES: app,demo", self.text("ci-integration.yml"))
        self.assertNotIn("COMPOSE_PROFILES: demo\n", self.text("ci-browser.yml"))

    def test_browser_e2e_has_no_skip_path(self):
        t = self.text("ci-browser.yml")
        block = t.split("\n  e2e:\n", 1)[1]
        self.assertNotIn("\n    if:", block)
        self.assertNotIn("steps.app.outputs.ready", block)
        self.assertIn("--require-project stack-auth", block)
        self.assertIn("make_dex_identity.py", block)

    def test_integration_runs_the_stack_suite(self):
        t = self.block("ci-integration.yml", "integration")
        self.assertIn("pytest ../tests/integration/stack", t)
        self.assertIn("RF_REQUIRE: has_compose has_integration", t)
        self.assertNotIn("--tail", t)


if __name__ == "__main__":
    unittest.main()
