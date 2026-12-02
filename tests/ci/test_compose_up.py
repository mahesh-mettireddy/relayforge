"""Staged Compose startup: one-shots must not be passed to `up --wait` unless a long-running service awaits them."""
import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


compose_up = load("compose_up", "scripts/ci/compose_up.py")
check_config = load("check_config", "deploy/compose/check_config.py")
ONE = {"relayforge.lifecycle": "oneshot"}


class PlanTest(unittest.TestCase):
    def test_awaited_oneshot_is_not_deferred(self):
        model = {"services": {
            "schema": {"labels": ONE},
            "temporal": {"depends_on": {"schema": {"condition": "service_completed_successfully"}}},
            "ns": {"labels": ONE, "depends_on": {"temporal": {"condition": "service_healthy"}}},
        }}
        self.assertEqual(compose_up.plan(model), (["temporal"], ["ns"]))

    def test_oneshot_awaited_by_long_running_is_not_deferred(self):
        model = {"services": {
            "ns": {"labels": ONE},
            "relay": {"depends_on": {"ns": {"condition": "service_completed_successfully"}}},
        }}
        self.assertEqual(compose_up.plan(model), (["relay"], []))

    def test_transitive_dependency_counts_as_started(self):
        model = {"services": {
            "a": {"labels": ONE},
            "b": {"labels": ONE, "depends_on": {"a": {}}},
            "svc": {"depends_on": {"b": {}}},
        }}
        self.assertEqual(compose_up.plan(model), (["svc"], []))


class ComposeFileTest(unittest.TestCase):
    def test_workflows_do_not_wait_on_the_whole_stack(self):
        for wf in (ROOT / ".github" / "workflows").glob("*.yml"):
            self.assertNotIn("compose up -d --build --wait --wait-timeout 600", wf.read_text(), wf.name)

    def test_check_config_requires_labels(self):
        model = {"networks": {"control": {"internal": True}}, "services": {
            "temporal-namespace": {"networks": {"control": {}}, "restart": "no", "cap_drop": ["ALL"], "mem_limit": "1m"},
        }}
        self.assertTrue(any("oneshot" in p for p in check_config.check(model)))


if __name__ == "__main__":
    unittest.main()
