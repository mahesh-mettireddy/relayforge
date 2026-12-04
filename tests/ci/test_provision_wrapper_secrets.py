"""The provisioning wrapper only reads secrets that the compose service it runs in actually mounts."""
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("provision_ci_identity", ROOT / "scripts/ci/provision_ci_identity.py")
prov = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = prov
spec.loader.exec_module(prov)

UID = "0b0f1f6e-3c1d-4d0e-9a53-6a4a1f0f7a11"
ENV = {"E2E_DEX_USER_ID": UID, "E2E_AUTHOR_DEX_USER_ID": "1b0f1f6e-3c1d-4d0e-9a53-6a4a1f0f7a11"}


def secrets_read(script: str) -> set[str]:
    return set(re.findall(r"/run/secrets/(\w+)", script))


def compose_binary():
    for candidate in (shutil.which("docker-compose"), "/projects/sandbox/tools/docker-compose"):
        if candidate and os.access(candidate, os.X_OK):
            return [candidate]
    return None


def migrate_secrets(files, tmp):
    binary = compose_binary()
    if binary is None:
        return None
    env = {**os.environ, "SECRETS_DIR": tmp, "COMPOSE_PROFILES": "app,demo"}
    env.pop("COMPOSE_FILE", None)
    cmd = [*binary, *(x for f in files for x in ("-f", f)), "config", "--format", "json"]
    out = subprocess.run(  # noqa: S603 (fixed compose binary and repository compose files)
        cmd, cwd=ROOT, env=env, capture_output=True, text=True, check=True,
    ).stdout
    mounted = json.loads(out)["services"]["migrate"].get("secrets") or []
    return {x if isinstance(x, str) else x["source"] for x in mounted}


class WrapperSecretsTest(unittest.TestCase):
    def test_seed_workflow_loads_on_a_host_python_without_the_backend(self):
        code = (
            "import sys; sys.path[:] = [p for p in sys.path if 'backend' not in p]\n"
            f"sys.path.insert(0, {str(ROOT / 'scripts/ci')!r})\n"
            "import provision_ci_identity as p\n"
            "body = p.load_workflow().run_body('00000000-0000-0000-0000-000000000001')\n"
            "assert body['mode'] == 'shadow' and 'relayforge' not in sys.modules, body\n"
        )
        result = subprocess.run(  # noqa: S603 (fixed interpreter, inline code)
            [sys.executable, "-I", "-c", code], cwd="/", env={}, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_seed_wrapper_reads_both_secrets_and_identity_wrapper_only_admin(self):
        self.assertEqual(secrets_read(prov.SEED_WRAPPER), {"pg_admin", "pg_api"})
        self.assertEqual(secrets_read(prov.WRAPPER), {"pg_admin"})

    def test_wrappers_fail_before_reading_a_missing_secret(self):
        for wrapper in (prov.WRAPPER, prov.SEED_WRAPPER):
            for name in secrets_read(wrapper):
                guard = wrapper.index(f"test -r /run/secrets/{name}")
                self.assertLess(guard, wrapper.index(f"$(cat /run/secrets/{name})"))
            self.assertIn("exit 1", wrapper)

    def test_seed_runs_with_the_demo_overlay_in_the_migrate_service(self):
        c = prov.build_seed_command(ENV)
        files = [c[i + 1] for i, x in enumerate(c) if x == "-f"]
        self.assertEqual(files, list(prov.SEED_COMPOSE_FILES))
        self.assertLess(c.index("-f"), c.index("run"))
        self.assertEqual(c[c.index("-ec") + 1], prov.SEED_WRAPPER)
        self.assertEqual(c[c.index("-ec") - 1], "migrate")

    def test_identity_command_uses_admin_only_wrapper(self):
        c = prov.build_command(ENV)
        self.assertEqual(c[c.index("-ec") + 1], prov.WRAPPER)
        self.assertNotIn("-f", c)

    def test_compose_model_mounts_every_secret_the_wrapper_reads(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            have = migrate_secrets(prov.SEED_COMPOSE_FILES, tmp)
            if have is None:
                self.skipTest("docker compose is not available")
            self.assertLessEqual(secrets_read(prov.SEED_WRAPPER), have)
            base = migrate_secrets(prov.SEED_COMPOSE_FILES[:1], tmp)
            self.assertLessEqual(secrets_read(prov.WRAPPER), base)


if __name__ == "__main__":
    unittest.main()
