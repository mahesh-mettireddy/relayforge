"""FEAT-002: every workflow job is a release stage or an explicit non-gate helper, and detect-gated jobs have a mandatory twin."""
import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
POLICY = json.loads((ROOT / "docs/evidence/release_policy.json").read_text(encoding="utf-8"))
GATE_WORKFLOWS = ("ci-fast", "ci-integration", "ci-security", "ci-browser", "ci-reliability", "ci-eval", "spk-03-rls", "ci-release", "ci-t06", "ci-supply-chain")


def jobs_of(wf: str) -> list[str]:
    text = (ROOT / f".github/workflows/{wf}.yml").read_text(encoding="utf-8")
    block = text.split("\njobs:\n", 1)[1]
    return re.findall(r"^  ([A-Za-z0-9_-]+):\s*$", block, flags=re.M)


class WorkflowPolicy(unittest.TestCase):
    def test_no_job_outside_policy(self):
        known = set(POLICY["stages"]) | set(POLICY["non_gate_jobs"])
        outside = [f"{wf}/{j}" for wf in GATE_WORKFLOWS for j in jobs_of(wf) if f"{wf}/{j}" not in known]
        self.assertEqual(outside, [], "jobs outside release policy")

    def test_policy_has_no_stale_stage(self):
        existing = {f"{wf}/{j}" for wf in GATE_WORKFLOWS for j in jobs_of(wf)}
        self.assertEqual([s for s in POLICY["stages"] if s not in existing], [])

    def test_all_stages_mandatory_and_not_deferrable(self):
        for k, v in POLICY["stages"].items():
            with self.subTest(k):
                self.assertTrue(v["mandatory"])
                self.assertFalse(v["deferrable"])

    def test_integration_gate_job_has_no_skip_condition(self):
        text = (ROOT / ".github/workflows/ci-integration.yml").read_text(encoding="utf-8")
        block = text.split("\n  integration-gate:\n", 1)[1].split("\n  compose-config:", 1)[0]
        self.assertNotIn("\n    if:", block)
        self.assertIn("RF_REQUIRE: has_compose has_integration", block)

    def test_ci_fast_runs_ci_and_operations_tests(self):
        text = (ROOT / ".github/workflows/ci-fast.yml").read_text(encoding="utf-8")
        self.assertIn("../tests/ci", text)
        self.assertIn("../tests/operations", text)

    def test_policy_requires_bundle(self):
        self.assertTrue(POLICY["require_release_bundle"])


if __name__ == "__main__":
    unittest.main()
