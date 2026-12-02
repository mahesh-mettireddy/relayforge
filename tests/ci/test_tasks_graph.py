"""RF-A03 / RF-A10: the task graph validator detects cycles, dangling dependencies and gate violations."""
import os
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts" / "ci"))
import sync_kiro_specs as s  # noqa: E402


def t(deps, tier="L1"):
    return {"title": "x", "tier": tier, "deps": deps, "exit": "x", "status": "NOT_STARTED"}


class Graph(unittest.TestCase):
    def setUp(self):
        # the script resolves docs/TASKS.md relative to the repo root
        self._cwd = os.getcwd()
        os.chdir(pathlib.Path(__file__).resolve().parents[2])
        self.addCleanup(os.chdir, self._cwd)

    def test_valid_graph(self):
        self.assertEqual(s.validate({"TASK-01": t([]), "TASK-02": t(["TASK-01"])}), [])

    def test_cycle_is_detected(self):
        bad = s.validate({"TASK-01": t(["TASK-02"]), "TASK-02": t(["TASK-01"])})
        self.assertTrue(any(b.startswith("cycle") for b in bad))

    def test_dangling_and_self_dependency(self):
        bad = s.validate({"TASK-01": t(["TASK-99", "TASK-01"])})
        self.assertTrue(any("dangling" in b for b in bad))
        self.assertTrue(any("itself" in b for b in bad))

    def test_ambiguous_all_is_rejected(self):
        self.assertTrue(any("ambiguous" in b for b in s.validate({"TASK-51": t(["ALL"])})))

    def test_range_expansion(self):
        self.assertEqual(s.expand("TASK-31..40"), [f"TASK-{i}" for i in range(31, 41)])
        self.assertEqual(s.expand("none"), [])

    def test_release_gate_rules(self):
        many = [f"TASK-{i:02d}" for i in range(10, 25)]
        g = {f"TASK-{i:02d}": t([]) for i in range(1, 60)}
        g["TASK-06"] = t(["TASK-51"])
        g["TASK-51"] = t(many + ["TASK-52"])
        bad = s.validate(g)
        self.assertTrue(any("TASK-06 must not depend" in b for b in bad))
        self.assertTrue(any("demo task" in b for b in bad))

    def test_real_graph_is_valid_and_specs_in_sync(self):
        tasks = s.parse()
        self.assertEqual(s.validate(tasks), [])
        for tier, spec in s.SPECS.items():
            path = pathlib.Path(".kiro/specs") / spec / "tasks.md"
            self.assertEqual(path.read_text(encoding="utf-8"), s.render(tier, tasks), spec)


if __name__ == "__main__":
    unittest.main()
