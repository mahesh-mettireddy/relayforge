"""Demo wiring: backup-role invariants of check_config.py, the demo override mounts and the shadow-run waiter."""
import copy
import importlib.util
import json
import pathlib
import re
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


check_config = load("check_config_glue", "deploy/compose/check_config.py")
wait_shadow = load("wait_shadow_run", "scripts/demo/wait_shadow_run.py")

HARD = {"cap_drop": ["ALL"], "mem_limit": "1", "restart": "unless-stopped"}
ONESHOT = {**HARD, "restart": "no", "labels": {"relayforge.lifecycle": "oneshot"}}


def model():
    return {
        "networks": {"data": {"internal": True}},
        "services": {
            "postgres": {**HARD, "networks": {"data": {}}, "secrets": [{"source": "pg_backup"}]},
            "backup": {**ONESHOT, "networks": {"data": {}}, "profiles": ["backup"],
                       "secrets": [{"source": "pg_backup"}, {"source": "backup_key"}],
                       "volumes": [{"type": "volume", "source": "backup-data", "target": "/backups"}]},
            "worker": {**HARD, "networks": {"data": {}}, "secrets": [{"source": "pg_worker"}],
                       "volumes": [{"type": "bind", "source": "/x", "target": "/y", "read_only": True}]},
        },
    }


def problems(m):
    return [p for p in check_config.check(m) if "backup" in p or "bind mount" in p or "pg_backup" in p]


class BackupInvariants(unittest.TestCase):
    def test_the_model_is_clean(self):
        self.assertEqual(problems(model()), [])

    def test_an_application_service_cannot_mount_pg_backup_or_the_key(self):
        for secret in ("pg_backup", "backup_key"):
            m = model()
            m["services"]["worker"]["secrets"].append({"source": secret})
            self.assertTrue(any(secret in p for p in problems(m)), secret)

    def test_backup_must_be_isolated(self):
        cases = {
            "extra secret": lambda b: b["secrets"].append({"source": "pg_worker"}),
            "extra network": lambda b: b["networks"].update({"app": {}}),
            "no profile": lambda b: b.update(profiles=[]),
            "restarts": lambda b: b.update(restart="unless-stopped", labels={}),
            "bind volume": lambda b: b["volumes"].append({"type": "bind", "source": "/h", "target": "/b"}),
        }
        for name, mutate in cases.items():
            m = copy.deepcopy(model())
            mutate(m["services"]["backup"])
            m["networks"]["app"] = {"internal": True}
            with self.subTest(name):
                self.assertTrue(problems(m))

    def test_application_bind_mounts_must_be_read_only(self):
        m = model()
        m["services"]["worker"]["volumes"][0]["read_only"] = False
        self.assertTrue(any("writable bind mount" in p for p in problems(m)))

    def test_backup_files_exist_and_the_image_is_pinned(self):
        text = (ROOT / "deploy/docker/backup.Dockerfile").read_text(encoding="utf-8")
        self.assertRegex(text, r"(?m)^FROM python:3\.12\.\d+-alpine3\.24@sha256:[0-9a-f]{64}$")
        self.assertIn("USER 10001", text)


class DemoOverride(unittest.TestCase):
    text = (ROOT / "examples/compose.demo.yml").read_text(encoding="utf-8")

    def test_every_new_mount_is_read_only_and_outside_production_files(self):
        mounts = re.findall(r"(?m)^\s+- (\.\./\.\./(?:examples|evals|deploy/demo)\S+)$", self.text)
        self.assertTrue(mounts)
        for m in mounts:
            self.assertTrue(m.endswith(":ro"), m)
        base = (ROOT / "deploy/compose/compose.yml").read_text(encoding="utf-8")
        for name in ("RELAYFORGE_FILE_ROOTS", "RELAYFORGE_EVAL_THRESHOLDS_FILE", "evals/"):
            self.assertNotIn(name, base)

    def test_api_and_worker_never_mount_the_dataset_directory_or_the_holdout(self):
        """B3-10: holdout expected outcomes are not on the api or worker filesystem. The API gets the two
        threshold files and nothing else of evals/; the worker gets none."""
        service = None
        seen = []
        for line in self.text.splitlines():
            header = re.match(r"^  ([a-z_-]+):\s*$", line)
            if header:
                service = header.group(1)
            mount = re.match(r"^\s+- (\S*evals\S*)$", line)
            if mount:
                seen.append((service, mount.group(1).strip("\"").split(":")[0]))
        self.assertTrue(seen)
        for service, source in seen:
            self.assertEqual(service, "api", f"{service} mounts {source}")
            self.assertRegex(source, r"evals/financial-reconciliation/thresholds\.v2(\.declaration)?\.json$")

    def test_thresholds_have_their_declaration_beside_them(self):
        d = ROOT / "evals/financial-reconciliation"
        self.assertTrue((d / "thresholds.v2.json").is_file())
        self.assertTrue((d / "thresholds.v2.declaration.json").is_file())

    def test_baseline_format_maps_every_category_the_baseline_emits(self):
        fmt = json.loads((ROOT / "deploy/demo/baseline-format.json").read_text(encoding="utf-8"))["category_map"]
        script = (ROOT / "examples/financial-reconciliation/baseline/baseline.py").read_text(encoding="utf-8")
        emitted = set(re.findall(r'"category": f?"([a-z_{}]+)"', script))
        emitted = {c.replace("{side}", s) for c in emitted for s in ("settlement", "ledger")}
        self.assertTrue({"amount_mismatch", "missing_in_ledger", "missing_in_settlement"} <= set(fmt))
        self.assertTrue(set(fmt) >= {c for c in emitted if "{" not in c})


class ShadowRunWaiter(unittest.TestCase):
    RUN = "8c1f5d0e-4a8e-4d6b-9a39-0d2a2f7f3c11"

    def test_the_run_id_is_found_wherever_provisioning_put_it(self):
        self.assertEqual(wait_shadow.find_run_id({"shadow_run_id": self.RUN}), self.RUN)
        self.assertEqual(wait_shadow.find_run_id({"steps": {"shadow": {"run_id": self.RUN.upper()}}}), self.RUN)
        self.assertEqual(wait_shadow.find_run_id({"steps": [{"x": 1}, {"run_id": self.RUN}]}), self.RUN)

    def test_no_id_or_a_bad_id_is_none(self):
        self.assertIsNone(wait_shadow.find_run_id({"workspace_id": self.RUN}))

    def test_latency_comes_from_the_servers_timestamps(self):
        self.assertEqual(wait_shadow.latency_seconds("2026-12-01T10:00:00Z", "2026-12-01T10:00:12.5+00:00"), 12.5)
        self.assertIsNone(wait_shadow.latency_seconds("2026-12-01T10:00:00Z", None))
        self.assertIsNone(wait_shadow.find_run_id({"run_id": "not-a-uuid"}))

    def test_terminal_states_match_the_run_status_enum(self):
        src = (ROOT / "backend/src/relayforge/domain/run.py").read_text(encoding="utf-8")
        for status in wait_shadow.TERMINAL:
            self.assertIn(f'= "{status}"', src)


class UpScript(unittest.TestCase):
    text = (ROOT / "scripts/demo/up.sh").read_text(encoding="utf-8")

    def test_shadow_run_is_requested_only_when_the_entry_point_supports_it(self):
        self.assertIn('grep -q -- "--start-shadow-run" <<<"$help_text"', self.text)
        self.assertIn("wait_shadow_run.py", self.text)

    def test_the_worker_is_recreated_with_the_tenant_only_when_it_changed(self):
        self.assertIn('[ "$tenant" != "${RELAYFORGE_ACTIVATION_SWEEP_TENANTS:-}" ]', self.text)

    def test_the_worker_is_recreated_before_the_shadow_run_is_admitted(self):
        recreate = self.text.index("recreating the worker with the demo workspace")
        flag = self.text.index("args+=(--start-shadow-run)")
        self.assertLess(recreate, flag)


if __name__ == "__main__":
    unittest.main()
