"""CI identity provisioning goes through the backend entry point, never ad hoc SQL, and is wired before the verifier."""
import importlib.util
import os
import pathlib
import re
import sys
import tempfile
import unittest
import uuid
from contextlib import redirect_stdout
from io import StringIO
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts/ci" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


prov = load("provision_ci_identity")
dex = load("make_dex_identity")
UID = "0b0f1f6e-3c1d-4d0e-9a53-6a4a1f0f7a11"


class BuildCommandTest(unittest.TestCase):
    def cmd(self, **env):
        return prov.build_command({"E2E_DEX_USER_ID": UID, **env})

    def test_runs_migrate_service_without_deps_or_shell_string(self):
        c = self.cmd()
        self.assertEqual(c[:5], ["docker", "compose", "run", "--rm", "--no-deps"])
        self.assertIn("migrate", c)
        self.assertEqual(c[c.index("--entrypoint") + 1], "/bin/sh")
        self.assertEqual(c[c.index("migrate") + 1], "-ec")

    def test_guards_and_arguments(self):
        c = self.cmd()
        for pair in (("-e", "RELAYFORGE_PROVISIONING_PROFILE=ci"),
                     ("-e", "RELAYFORGE_PROVISIONING_ISSUERS=http://localhost:8080/dex"),
                     ("-e", "RELAYFORGE_ENV=ci")):
            self.assertTrue(any(c[i:i + 2] == list(pair) for i in range(len(c) - 1)), pair)
        tail = c[c.index("ensure-member"):]
        self.assertEqual(tail, ["ensure-member", "--profile", "ci", "--issuer", "http://localhost:8080/dex",
                                "--dex-user-id", UID, "--email", "ci-user@example.test",
                                "--workspace", "ci-workspace", "--role", "operator"])

    def test_issuer_override_applies_to_guard_and_flag(self):
        c = self.cmd(DEX_ISSUER="http://localhost:9/dex")
        self.assertIn("RELAYFORGE_PROVISIONING_ISSUERS=http://localhost:9/dex", c)
        self.assertEqual(c[c.index("--issuer") + 1], "http://localhost:9/dex")

    def test_isolation_workspaces_have_distinct_slugs_and_foreign_subject(self):
        second = prov.build_command({"E2E_DEX_USER_ID": UID}, workspace="ci-workspace-secondary")
        foreign = prov.build_command({"E2E_DEX_USER_ID": UID}, workspace="ci-workspace-foreign", foreign=True)
        self.assertEqual(second[second.index("--workspace") + 1], "ci-workspace-secondary")
        self.assertEqual(second[second.index("--dex-user-id") + 1], UID)
        self.assertEqual(foreign[foreign.index("--workspace") + 1], "ci-workspace-foreign")
        foreign_id = foreign[foreign.index("--dex-user-id") + 1]
        self.assertEqual(str(uuid.UUID(foreign_id)), foreign_id)
        self.assertNotEqual(foreign_id, UID)
        self.assertEqual(foreign[foreign.index("--role") + 1], "operator")

    def test_connector_author_uses_a_separate_identity_and_existing_role(self):
        author = str(uuid.uuid5(uuid.UUID(UID), "author"))
        env = {"E2E_DEX_USER_ID": UID, "E2E_AUTHOR_DEX_USER_ID": author}
        command = prov.build_command(env, connector_author=True)
        self.assertEqual(command[command.index("ensure-member"):], [
            "ensure-member", "--profile", "ci", "--issuer", prov.DEFAULT_ISSUER,
            "--dex-user-id", author, "--email", "ci-author@example.test",
            "--workspace", "ci-workspace", "--role", "integration_engineer",
        ])
        with self.assertRaises(SystemExit):
            prov.build_command({**env, "E2E_AUTHOR_DEX_USER_ID": UID}, connector_author=True)
        with self.assertRaises(SystemExit):
            prov.build_command({**env, "DEX_ISSUER": "http://localhost:9/dex"}, connector_author=True)
        with self.assertRaises(SystemExit):
            prov.build_command(env, workspace="ci-workspace-secondary", connector_author=True)

    def test_seed_command_names_every_role_with_distinct_identities_and_starts_the_run(self):
        author = str(uuid.uuid5(uuid.UUID(UID), "author"))
        env = {"E2E_DEX_USER_ID": UID, "E2E_AUTHOR_DEX_USER_ID": author, "E2E_PASSWORD": "s3cret-value-xyz"}  # noqa: S106
        command = prov.build_seed_command(env, wait_seconds=120)
        tail = command[command.index("ensure-demo-workspace"):]
        self.assertEqual(tail[:2], ["ensure-demo-workspace", "--profile"])
        self.assertIn("--start-shadow-run", tail)
        self.assertEqual(tail[tail.index("--validation-wait-seconds") + 1], "120")
        ids = [tail[i + 1] for i, a in enumerate(tail) if a.endswith("-dex-user-id")]
        self.assertEqual(len(ids), 6)
        self.assertEqual(len(set(ids)), 6)  # operator, engineer, reviewer, publisher, evaluator, activator differ
        self.assertEqual(tail[tail.index("--operator-dex-user-id") + 1], UID)
        self.assertEqual(tail[tail.index("--engineer-dex-user-id") + 1], author)
        self.assertNotIn("s3cret-value-xyz", "\n".join(command))
        with self.assertRaises(SystemExit):
            prov.build_seed_command({"E2E_DEX_USER_ID": UID, "E2E_AUTHOR_DEX_USER_ID": UID})

    def test_auditor_is_limited_to_an_independent_identity_in_the_primary_ci_workspace(self):
        auditor = str(uuid.uuid5(uuid.UUID(UID), "auditor"))
        env = {"E2E_DEX_USER_ID": UID, "E2E_AUDITOR_DEX_USER_ID": auditor}
        command = prov.build_command(env, auditor=True)
        self.assertEqual(command[command.index("ensure-member"):], [
            "ensure-member", "--profile", "ci", "--issuer", prov.DEFAULT_ISSUER,
            "--dex-user-id", auditor, "--email", dex.AUDITOR_EMAIL,
            "--workspace", "ci-workspace", "--role", "auditor",
        ])
        with self.assertRaises(SystemExit):
            prov.build_command({**env, "E2E_AUDITOR_DEX_USER_ID": UID}, auditor=True)
        with self.assertRaises(SystemExit):
            prov.build_command({**env, "E2E_AUTHOR_DEX_USER_ID": auditor}, auditor=True)
        with self.assertRaises(SystemExit):
            prov.build_command(env, workspace="ci-workspace-secondary", auditor=True)
        with self.assertRaises(SystemExit):
            prov.build_command({**env, "DEX_ISSUER": "http://localhost:9/dex"}, auditor=True)

    def test_seed_fails_on_not_available_steps_and_never_invents_a_run(self):
        self.assertEqual(prov.not_available({"steps": {"a": {"status": "REGISTERED"}}}), [])
        self.assertEqual(
            prov.not_available({"steps": {"contract_draft": {"status": "NOT_AVAILABLE", "reason": "why"}}}),
            ["contract_draft: why"],
        )
        self.assertTrue(prov.not_available({}))

    def test_wrapper_reads_secret_inside_the_container_and_no_password_in_argv(self):
        c = self.cmd(E2E_PASSWORD="s3cret-value-xyz")  # noqa: S106 synthetic
        wrapper = c[c.index("-ec") + 1]
        self.assertIn("RELAYFORGE_MIGRATE_DSN", wrapper)
        self.assertIn("$(cat /run/secrets/pg_admin)", wrapper)
        self.assertIn("python -m relayforge.entrypoints.provisioning", wrapper)
        joined = "\n".join(c)
        self.assertNotIn("s3cret-value-xyz", joined)
        self.assertNotRegex(joined.replace("$(cat /run/secrets/pg_admin)", ""), r"password=[^\"$]")
        self.assertNotIn("E2E_PASSWORD", joined)

    def test_rejects_missing_or_malformed_user_id(self):
        for bad in ("", "not-a-uuid", UID.replace("-", ""), UID.upper()):
            with self.assertRaises(SystemExit, msg=bad):
                prov.build_command({"E2E_DEX_USER_ID": bad})
        with self.assertRaises(SystemExit):
            prov.build_command({})

    def test_flags_are_accepted_by_the_backend_parser(self):
        # The backend entry point exists on the integration candidate only. The feat/operational-readiness branch has no
        # provisioning code, so the check is skipped there (and only there: the file is absent). Wherever the file is
        # present the import must succeed. The one tolerated exception is the plain-python `ci-fast/docs` unittest run,
        # which has no psycopg; the ci-fast backend job sets RF_REQUIRE_BACKEND=1 so the import is mandatory there.
        entry = ROOT / "backend/src/relayforge/entrypoints/provisioning.py"
        if not entry.exists():
            self.skipTest("backend/src/relayforge/entrypoints/provisioning.py is not on this branch")
        sys.path.insert(0, str(ROOT / "backend/src"))
        try:
            try:
                from relayforge.entrypoints.provisioning import build_parser
            except ModuleNotFoundError as err:
                if err.name != "psycopg" or os.environ.get("RF_REQUIRE_BACKEND") == "1":
                    raise
                self.skipTest("psycopg is not installed in this interpreter (plain-python docs job)")
        finally:
            sys.path.remove(str(ROOT / "backend/src"))
        c = self.cmd()
        ns = build_parser().parse_args(c[c.index("ensure-member"):])
        self.assertEqual((ns.profile, ns.role, ns.workspace, ns.member_dex_user_id), ("ci", "operator", "ci-workspace", UID))


PUBLISHER = str(uuid.uuid5(uuid.UUID(UID), "publisher-login"))
AUTHOR = str(uuid.uuid5(uuid.UUID(UID), "author"))
PUBLISH_ENV = {"E2E_DEX_USER_ID": UID, "E2E_AUTHOR_DEX_USER_ID": AUTHOR, "E2E_PUBLISHER_DEX_USER_ID": PUBLISHER}


class PublisherCommandTest(unittest.TestCase):
    def test_binds_a_separate_publisher_to_one_contract_with_a_short_ttl(self):
        contract = str(uuid.uuid4())
        command = prov.build_publisher_command(PUBLISH_ENV, contract)
        tail = command[command.index("ensure-scoped-member"):]
        self.assertEqual(tail, [
            "ensure-scoped-member", "--profile", "ci", "--issuer", prov.DEFAULT_ISSUER,
            "--dex-user-id", PUBLISHER, "--email", dex.PUBLISHER_EMAIL,
            "--workspace", "ci-workspace", "--role", "publisher",
            "--resource-id", contract, "--ttl-minutes", str(prov.PUBLISHER_TTL_MINUTES),
        ])
        self.assertLessEqual(prov.PUBLISHER_TTL_MINUTES, 480)

    def test_the_publisher_is_never_the_operator_the_author_or_a_derived_seed_role(self):
        for taken in (UID, AUTHOR, prov.seed_identities(PUBLISH_ENV)["publisher"]):
            with self.assertRaises(SystemExit, msg=taken):
                prov.build_publisher_command({**PUBLISH_ENV, "E2E_PUBLISHER_DEX_USER_ID": taken}, str(uuid.uuid4()))
        with self.assertRaises(SystemExit):
            prov.build_publisher_command({**PUBLISH_ENV, "DEX_ISSUER": "http://localhost:9/dex"}, str(uuid.uuid4()))
        with self.assertRaises(SystemExit):
            prov.build_publisher_command(PUBLISH_ENV, "not-a-uuid")

    def test_flags_are_accepted_by_the_backend_parser(self):
        entry = ROOT / "backend/src/relayforge/entrypoints/provisioning.py"
        if not entry.exists():
            self.skipTest("no provisioning entry point on this branch")
        sys.path.insert(0, str(ROOT / "backend/src"))
        try:
            try:
                from relayforge.entrypoints.provisioning import build_parser
            except ModuleNotFoundError as err:
                if err.name != "psycopg" or os.environ.get("RF_REQUIRE_BACKEND") == "1":
                    raise
                self.skipTest("psycopg is not installed in this interpreter (plain-python docs job)")
        finally:
            sys.path.remove(str(ROOT / "backend/src"))
        command = prov.build_publisher_command(PUBLISH_ENV, str(uuid.uuid4()))
        ns = build_parser().parse_args(command[command.index("ensure-scoped-member"):])
        self.assertEqual((ns.role, ns.workspace, ns.member_dex_user_id), ("publisher", "ci-workspace", PUBLISHER))


class PublishFixtureApi:
    """The engineer's API: reads the published demo contract and drafts a disposable one."""

    def __init__(self, published="rev-1", created_draft=True):
        self.calls, self.published, self.created_draft = [], published, created_draft
        self.draft = {k: {"k": k} for k in prov.DRAFT_FIELDS}

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path == "/v1/contracts/c-1":
            return 200, {"id": "c-1", "latest_published_revision_id": self.published}
        if path == "/v1/contracts/c-1/revisions/rev-1":
            return 200, {**self.draft, "id": "rev-1", "state": "PUBLISHED", "content_hash": "f" * 64}
        if (method, path) == ("POST", "/v1/contracts"):
            return 201, {"id": CONTRACT, "draft_revision_id": str(uuid.uuid4()) if self.created_draft else None}
        return 500, {}


CONTRACT = str(uuid.uuid4())


class SeedPublishFixtureTest(unittest.TestCase):
    def test_drafts_a_disposable_contract_from_the_published_one_and_binds_the_publisher(self):
        api, ran = PublishFixtureApi(), []
        out = prov.seed_publish_fixture(api, "c-1", lambda c: ran.append(c) or 0, PUBLISH_ENV)
        self.assertEqual(out, {"E2E_PUBLISH_CONTRACT_ID": CONTRACT})
        post = next(c for c in api.calls if c[0] == "POST")
        self.assertEqual(set(post[2]["draft"]), set(prov.DRAFT_FIELDS))
        self.assertTrue(post[2]["name"].startswith("CI publish check "))
        self.assertEqual(len(ran), 1)
        self.assertEqual(ran[0][ran[0].index("--resource-id") + 1], CONTRACT)
        self.assertEqual(ran[0][ran[0].index("--role") + 1], "publisher")
        self.assertFalse([c for c in api.calls if c[1].endswith("/publish")], "the seed never publishes")

    def test_stops_without_a_published_source_a_draft_or_a_publisher(self):
        with self.assertRaises(SystemExit):
            prov.seed_publish_fixture(PublishFixtureApi(published=None), "c-1", lambda c: 0, PUBLISH_ENV)
        with self.assertRaises(SystemExit):
            prov.seed_publish_fixture(PublishFixtureApi(created_draft=False), "c-1", lambda c: 0, PUBLISH_ENV)
        with self.assertRaises(SystemExit) as raised:
            prov.seed_publish_fixture(PublishFixtureApi(), "c-1", lambda c: 2, PUBLISH_ENV)
        self.assertIn("exit 2", str(raised.exception))


class FakeApi:
    """Records the calls of the L1 seed and answers like the API contract (api_040, api_043, api_044)."""

    def __init__(self, resume_conflict=False, refuse=None):
        self.calls, self.resume_conflict, self.refuse = [], resume_conflict, refuse
        self.runs = 0

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if self.refuse and self.refuse in path:
            return 403, {"code": "FORBIDDEN"}
        if method == "GET" and path.count("/") == 3:
            return 200, {"contract_revision_id": str(uuid.uuid4()), "revision": 3, "status": "COMPLETED"}
        if path == "/v1/runs":
            self.runs += 1
            return 202, {"run_id": str(uuid.uuid4())}
        if body and body.get("type") == "RESUME" and self.resume_conflict and body["expected_control_revision"] == 0:
            return 409, {"code": "CONTROL_REVISION_CONFLICT", "details": {"current_control_revision": 5}}
        return 202, {}


class SeedL1FixturesTest(unittest.TestCase):
    RUN = str(uuid.uuid4())

    def seed(self, api, **kw):
        return prov.seed_l1_fixtures(api, self.RUN, lambda rid: {"status": "COMPLETED"}, **kw)

    def test_two_disposable_shadow_runs_are_admitted_and_steered_through_the_api(self):
        api = FakeApi()
        out = self.seed(api, author_connector_body={"name": "n"})
        admitted = [c for c in api.calls if c[1] == "/v1/runs"]
        self.assertEqual(len(admitted), 2)
        self.assertTrue(all(c[2]["mode"] == "shadow" for c in admitted), "L1 only: never a live run")
        commands = [c[2]["type"] for c in api.calls if c[1].endswith("/commands")]
        self.assertEqual(commands, ["PAUSE", "RESUME"])
        self.assertTrue(any(c[1].endswith("/cancel") for c in api.calls))
        self.assertEqual(out["E2E_ALLOW_MUTATION"], "1")
        self.assertEqual(out["E2E_BIND_SQL_READ"], "1")
        self.assertNotEqual(out["E2E_COMMAND_RUN_ID"], out["E2E_CANCEL_RUN_ID"])
        self.assertEqual(out["E2E_CONNECTOR_JSON"], '{"name":"n"}')
        uuid.UUID(out["E2E_COMMAND_RUN_ID"])

    def test_resume_retries_once_with_the_control_revision_the_server_names(self):
        api = FakeApi(resume_conflict=True)
        self.seed(api)
        resumes = [c[2]["expected_control_revision"] for c in api.calls if c[2] and c[2].get("type") == "RESUME"]
        self.assertEqual(resumes, [0, 5])

    def test_resume_waits_until_the_run_is_paused(self):
        api = FakeApi(resume_conflict=True)
        states = iter(["PAUSING", "PAUSING", "PAUSED"])
        call = api.call

        def call_with_states(method, path, body=None):
            code, answer = call(method, path, body)
            if method == "GET" and path.count("/") == 3 and not answer.get("status") == "x":
                answer = {**answer, "status": next(states, "PAUSED")}
            return code, answer

        api.call = call_with_states
        with mock.patch.object(prov.time, "sleep"):
            prov.pause_then_resume(api, self.RUN)
        kinds = [c[2].get("type") if c[2] else c[0] for c in api.calls]
        self.assertEqual(kinds, ["PAUSE", "GET", "GET", "GET", "RESUME", "RESUME"])

    def test_a_refusal_stops_the_seed_instead_of_inventing_a_state(self):
        with self.assertRaises(SystemExit) as raised:
            self.seed(FakeApi(refuse="/cancel"))
        self.assertIn("api_044", str(raised.exception))

    def test_no_l2_fixture_is_seeded(self):
        api = FakeApi()
        self.seed(api)
        self.assertFalse([c for c in api.calls if "approval" in c[1] or "activation" in c[1]])


class MakeDexIdentityTest(unittest.TestCase):
    def test_writes_user_id_equal_to_rendered_config_and_never_prints_password(self):
        with tempfile.TemporaryDirectory() as d:
            cfg, env = pathlib.Path(d, "dex.yaml"), pathlib.Path(d, "env")
            cfg.write_text("issuer: x\nenablePasswordDB: false\nconnectors:\n  - id: mock\nstorage:\n  type: memory\n")
            env.write_text("")
            out = StringIO()
            argv, sys.argv = sys.argv, ["x", "--config", str(cfg), "--github-env", str(env), "--with-connector-author"]
            try:
                with redirect_stdout(out):
                    self.assertEqual(dex.main(), 0)
            finally:
                sys.argv = argv
            values = dict(line.split("=", 1) for line in env.read_text().splitlines())
            uid = values["E2E_DEX_USER_ID"]
            self.assertEqual(str(uuid.UUID(uid)), uid)
            self.assertIn(f"userID: {uid}", cfg.read_text())
            author_id = values["E2E_AUTHOR_DEX_USER_ID"]
            self.assertNotEqual(uid, author_id)
            self.assertIn(f"userID: {author_id}", cfg.read_text())
            self.assertNotEqual(values["E2E_PASSWORD"], values["E2E_AUTHOR_PASSWORD"])
            for password in (values["E2E_PASSWORD"], values["E2E_AUTHOR_PASSWORD"]):
                self.assertNotIn(password, cfg.read_text())
                self.assertEqual(
                    [line for line in out.getvalue().splitlines() if password in line],
                    [f"::add-mask::{password}"],
                )


class MakeDexPublisherTest(unittest.TestCase):
    def test_the_publisher_is_a_separate_masked_identity_with_its_own_password(self):
        with tempfile.TemporaryDirectory() as d:
            cfg, env = pathlib.Path(d, "dex.yaml"), pathlib.Path(d, "env")
            cfg.write_text("issuer: x\nenablePasswordDB: false\nconnectors:\n  - id: mock\nstorage:\n  type: memory\n")
            env.write_text("")
            out = StringIO()
            argv, sys.argv = sys.argv, [
                "x", "--config", str(cfg), "--github-env", str(env),
                "--with-connector-author", "--with-auditor", "--with-publisher",
            ]
            try:
                with redirect_stdout(out):
                    self.assertEqual(dex.main(), 0)
            finally:
                sys.argv = argv
            values = dict(line.split("=", 1) for line in env.read_text().splitlines())
            ids = {values[k] for k in ("E2E_DEX_USER_ID", "E2E_AUTHOR_DEX_USER_ID", "E2E_AUDITOR_DEX_USER_ID", "E2E_PUBLISHER_DEX_USER_ID")}
            self.assertEqual(len(ids), 4)
            self.assertEqual(values["E2E_PUBLISHER_USER"], dex.PUBLISHER_EMAIL)
            self.assertIn(f"userID: {values['E2E_PUBLISHER_DEX_USER_ID']}", cfg.read_text())
            passwords = {values[k] for k in ("E2E_PASSWORD", "E2E_AUTHOR_PASSWORD", "E2E_AUDITOR_PASSWORD", "E2E_PUBLISHER_PASSWORD")}
            self.assertEqual(len(passwords), 4)
            for password in passwords:
                self.assertNotIn(password, cfg.read_text())
                self.assertEqual([x for x in out.getvalue().splitlines() if password in x], [f"::add-mask::{password}"])

    def test_the_browser_job_creates_and_scrubs_the_publisher(self):
        text = (ROOT / ".github/workflows/ci-browser.yml").read_text()
        self.assertIn("make_dex_identity.py --config .ci-secrets/dex_config.yaml --with-connector-author --with-auditor --with-publisher", text)
        self.assertEqual(text.count("--scrub-env E2E_PUBLISHER_PASSWORD"), 2)


class WorkflowOrderTest(unittest.TestCase):
    def job(self, name, start, end):
        t = (ROOT / ".github/workflows" / name).read_text()
        t = t.split(start, 1)[1]
        return t.split(end, 1)[0] if end else t

    def check(self, text, later):
        i = text.index("provision_ci_identity.py")
        self.assertLess(text.index("compose_up.py"), i)
        self.assertLess(text.index("verify_stack.py"), i)
        self.assertLess(i, text.index("check_ci_identity.py"))
        self.assertLess(i, text.index(later))
        step = text[text.rindex("      - name:", 0, i):text.index("      - ", i)]
        self.assertIn("Provision the CI identity (supported entry point)", step)
        for forbidden in ("continue-on-error", "if:", "|| true", "|| echo"):
            self.assertNotIn(forbidden, step)
        self.assertEqual(len(re.findall(r"check_ci_identity\.py --base-url", text)), 1)
        self.assertNotIn("No provisioning entry point", text)

    def test_browser(self):
        job = self.job("ci-browser.yml", "\n  e2e:\n", None)
        self.check(job, "npx playwright test")
        validate = job.index("--validate-example-connector")
        self.assertLess(job.index("--register-sql-revision"), validate)
        self.assertLess(job.index("examples/compose.demo.yml"), validate)
        seed = job.index("--seed-demo-workspace")
        self.assertLess(validate, seed)
        self.assertLess(seed, job.index("npx playwright test"))

    def test_integration(self):
        self.check(self.job("ci-integration.yml", "\n  integration:\n", "\n  examples:"), "pytest ../tests/integration/stack")

    def test_ci_fast_backend_job_requires_the_backend_import(self):
        text = (ROOT / ".github/workflows/ci-fast.yml").read_text(encoding="utf-8")
        step = text.split("Lint, types, architecture contracts, unit tests", 1)[1].split("\n      - name:", 1)[0]
        self.assertIn('RF_REQUIRE_BACKEND: "1"', step)
        self.assertIn("uv run pytest ../tests/ci -q", step)


if __name__ == "__main__":
    unittest.main()
