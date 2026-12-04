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


def on_block(wf: str) -> dict[str, dict[str, object]]:
    """Parse the top-level `on:` mapping without PyYAML (ci-fast docs runs unittest on a plain setup-python).

    Handles the shapes the repo uses: `event:` with nested `key: [a, b]` inline lists or `- item` lists, and bare events.
    """
    lines = (ROOT / f".github/workflows/{wf}.yml").read_text(encoding="utf-8").splitlines()
    start = lines.index("on:")
    events: dict[str, dict[str, object]] = {}
    event = key = None
    for line in lines[start + 1 :]:
        if line and not line.startswith(" "):
            break
        if not line.strip() or line.strip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        body = line.strip()
        if indent == 2:
            event, key = body.rstrip(":"), None
            events[event] = {}
        elif indent == 4 and event and ":" in body and not body.startswith("-"):
            key, _, value = body.partition(":")
            value = value.strip()
            events[event][key] = [v.strip().strip("\"'") for v in value[1:-1].split(",")] if value.startswith("[") else value
        elif body.startswith("- ") and event:
            events[event].setdefault("items", []).append(body[2:].strip().strip("\"'"))  # type: ignore[union-attr]
    return events


ALL_WORKFLOWS = (
    "ci-browser", "ci-eval", "ci-fast", "ci-integration", "ci-oci-arm64", "ci-oci-browser", "ci-release", "ci-reliability", "ci-security", "ci-supply-chain",
    "ci-t06", "gemini-probe", "spk-02-temporal", "spk-03-rls", "spk-04-presidio", "spk-05-connectors", "spk-06-sse",
)
LONG_LIVED = ["main", "chore/ci-strategy", "integration/**"]
# Every long-lived ref that the gate evaluates needs its own push run for the head SHA (verify_release_gate.py selects
# runs by head_sha and workflow path, any event). main is included because release mode trusts refs/heads/main.
# Events per workflow (push branches, or tags for ci-release). schedule and workflow_dispatch are pinned too.
EXPECTED_TRIGGERS: dict[str, dict[str, object]] = {
    "ci-browser": {"events": {"pull_request", "push", "workflow_dispatch"}, "push": LONG_LIVED},
    "ci-eval": {"events": {"push", "schedule", "workflow_dispatch"}, "push": ["main"]},
    "ci-fast": {"events": {"pull_request", "push"}, "push": LONG_LIVED},
    "ci-integration": {"events": {"pull_request", "push", "workflow_dispatch"}, "push": LONG_LIVED},
    "ci-oci-arm64": {"events": {"push", "workflow_dispatch"}, "push": ["integration/**"]},
    "ci-oci-browser": {"events": {"workflow_dispatch"}, "push": None},
    "ci-release": {"events": {"push", "workflow_dispatch"}, "push": None, "tags": ["v*"]},
    "ci-reliability": {"events": {"pull_request", "push", "schedule", "workflow_dispatch"}, "push": LONG_LIVED},
    "ci-security": {"events": {"pull_request", "push", "workflow_dispatch"}, "push": LONG_LIVED},
    "ci-supply-chain": {"events": {"pull_request", "push", "schedule", "workflow_dispatch"}, "push": LONG_LIVED},
    "ci-t06": {"events": {"pull_request", "push", "workflow_dispatch"}, "push": LONG_LIVED},
    "gemini-probe": {"events": {"workflow_dispatch"}, "push": None},
    "spk-02-temporal": {"events": {"pull_request", "push", "workflow_dispatch"}, "push": LONG_LIVED},
    "spk-03-rls": {"events": {"pull_request", "push", "workflow_dispatch"}, "push": LONG_LIVED},
    "spk-04-presidio": {"events": {"pull_request", "push", "workflow_dispatch"}, "push": LONG_LIVED},
    "spk-05-connectors": {"events": {"pull_request", "push", "workflow_dispatch"}, "push": LONG_LIVED},
    "spk-06-sse": {"events": {"pull_request", "push", "workflow_dispatch"}, "push": LONG_LIVED},
}
PR_ONLY_CANCEL = "${{ github.event_name == 'pull_request' }}"


class WorkflowTriggers(unittest.TestCase):
    def test_table_covers_every_workflow_file(self):
        on_disk = sorted(p.stem for p in (ROOT / ".github/workflows").glob("*.yml"))
        self.assertEqual(on_disk, sorted(ALL_WORKFLOWS))
        self.assertEqual(sorted(EXPECTED_TRIGGERS), sorted(ALL_WORKFLOWS))

    def test_triggers_match_pinned_table(self):
        for wf, want in EXPECTED_TRIGGERS.items():
            with self.subTest(wf):
                got = on_block(wf)
                self.assertEqual(set(got), want["events"])
                push = got.get("push", {})
                self.assertEqual(push.get("branches"), want["push"])
                if "tags" in want:
                    self.assertEqual(push.get("tags"), want["tags"])

    def test_no_push_branches_ignore(self):
        for wf in ALL_WORKFLOWS:
            with self.subTest(wf):
                self.assertNotIn("branches-ignore", on_block(wf).get("push", {}))

    def test_push_is_limited_to_long_lived_refs(self):
        for wf in ALL_WORKFLOWS:
            branches = on_block(wf).get("push", {}).get("branches") or []
            with self.subTest(wf):
                self.assertTrue(set(branches) <= set(LONG_LIVED), branches)

    def test_pull_request_triggers_are_kept(self):
        for wf in ("ci-fast", "ci-integration", "ci-security", "ci-browser", "ci-t06", "ci-supply-chain", "ci-reliability", "spk-03-rls"):
            with self.subTest(wf):
                self.assertIn("pull_request", on_block(wf))

    def test_gate_workflows_produce_evidence_for_candidate_and_main(self):
        # Stage workflows need a run for the head SHA on integration/** (no PR exists) and on main (release mode).
        stage_wfs = sorted({k.split("/")[0] for k in POLICY["stages"]} - {"ci-eval"})
        for wf in stage_wfs:
            with self.subTest(wf):
                push = on_block(wf)["push"]
                self.assertTrue({"main", "integration/**"} <= set(push["branches"]))
                # A paths filter would leave head SHAs that touch other files without evidence for this mandatory stage.
                self.assertNotIn("paths", push)
                self.assertNotIn("paths-ignore", push)
        self.assertEqual(on_block("ci-eval")["push"]["branches"], ["main"])

    def test_cancel_in_progress_only_for_pull_requests(self):
        for wf in ALL_WORKFLOWS:
            text = (ROOT / f".github/workflows/{wf}.yml").read_text(encoding="utf-8")
            values = re.findall(r"^\s*cancel-in-progress:\s*(.+?)\s*$", text, flags=re.M)
            with self.subTest(wf):
                if wf == "ci-release":
                    self.assertEqual(values, [])
                    self.assertNotIn("concurrency:", text)
                else:
                    self.assertEqual(values, [PR_ONLY_CANCEL])
                    self.assertIn(f"group: {wf}-${{{{ github.event_name }}}}-${{{{ github.ref }}}}", text)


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
