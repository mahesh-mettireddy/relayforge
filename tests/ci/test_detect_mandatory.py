"""FEAT-002: dev detection may skip, the mandatory path may not."""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
BASH = shutil.which("bash") or "bash"


def detect(tree: pathlib.Path, require: str = "") -> subprocess.CompletedProcess[str]:
    out = tree / "out.txt"
    env = {"PATH": os.environ.get("PATH", ""), "GITHUB_OUTPUT": str(out), "RF_REQUIRE": require}
    return subprocess.run(  # noqa: S603  (fixed script path, no user input)
        [BASH, str(ROOT / "scripts/ci/detect.sh")], cwd=tree, env=env, capture_output=True, text=True, check=False
    )


class DetectMandatory(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tree = pathlib.Path(self._tmp.name)
        (self.tree / "deploy/compose").mkdir(parents=True)
        (self.tree / "deploy/compose/compose.yml").write_text("services: {}\n")
        (self.tree / "tests/integration/retention").mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def test_dev_mode_reports_false_and_succeeds(self):
        r = detect(self.tree)
        self.assertEqual(r.returncode, 0)
        self.assertIn("has_integration=false", (self.tree / "out.txt").read_text())

    def test_mandatory_mode_fails_when_suite_absent(self):
        r = detect(self.tree, "has_compose has_integration")
        self.assertEqual(r.returncode, 1)
        self.assertIn("has_integration", r.stderr)

    def test_mandatory_mode_fails_for_unknown_name(self):
        self.assertEqual(detect(self.tree, "has_typo").returncode, 1)

    def test_mandatory_mode_passes_when_suite_present(self):
        (self.tree / "tests/integration/stack").mkdir()
        r = detect(self.tree, "has_compose has_integration")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_retention_dir_alone_does_not_satisfy_integration(self):
        self.assertIn("has_integration=false", detect(self.tree).stdout + (self.tree / "out.txt").read_text())

    def test_chaos_and_performance_are_distinct_mandatory_inputs(self):
        for name in ("reliability", "chaos"):
            (self.tree / "tests" / name).mkdir()
        result = detect(self.tree, "has_chaos has_performance")
        self.assertEqual(result.returncode, 1)
        self.assertIn("has_performance", result.stderr)
        (self.tree / "tests/performance").mkdir()
        self.assertEqual(detect(self.tree, "has_chaos has_performance").returncode, 0)


if __name__ == "__main__":
    unittest.main()
