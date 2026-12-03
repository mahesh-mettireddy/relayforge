"""ADR-22 gate check (scripts/ci/check_write_gate.py): a profile that enables writes fails while the gate is closed."""
import importlib.util
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("check_write_gate", ROOT / "scripts/ci/check_write_gate.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

RUN = "https://github.com/o/r/actions/runs/42"


def make_root(tmp: str, rows: list[str], profile: str | None) -> str:
    root = pathlib.Path(tmp)
    gate = root / "backend" / "src" / "relayforge" / "forge"
    gate.mkdir(parents=True)
    (gate / "write_gate.py").write_text((ROOT / "backend/src/relayforge/forge/write_gate.py").read_text())
    (root / "docs" / "evidence").mkdir(parents=True)
    (root / "docs" / "evidence" / "status_overrides.csv").write_text("\n".join(["ID,status,evidence", *rows]) + "\n")
    if profile is not None:
        (root / "deploy" / "compose").mkdir(parents=True)
        (root / "deploy" / "compose" / "worker.env").write_text(profile)
    return str(root)


class WriteGateCheckTest(unittest.TestCase):
    def run_check(self, rows, profile):
        with tempfile.TemporaryDirectory() as tmp:
            return check.main(["--root", make_root(tmp, rows, profile)])

    def test_no_profile_enabling_writes_passes_while_closed(self):
        self.assertEqual(self.run_check([], "RELAYFORGE_TASK_QUEUE=q\n"), 0)

    def test_profile_enabling_writes_fails_while_closed(self):
        self.assertEqual(self.run_check([f"T09,VERIFIED,{RUN}"], "RELAYFORGE_ENABLE_WRITE_CAPABILITY=1\n"), 1)

    def test_a_disabled_flag_is_not_an_enabling_profile(self):
        self.assertEqual(self.run_check([], "RELAYFORGE_ENABLE_WRITE_CAPABILITY=0\n"), 0)

    def test_profile_enabling_writes_passes_when_every_required_test_is_verified(self):
        rows = [f"{t},VERIFIED,{RUN}" for t in ("T09", "T12", "T13", "T14", "T16", "T17", "T22")]
        self.assertEqual(self.run_check(rows, "RELAYFORGE_ENABLE_WRITE_CAPABILITY=true\n"), 0)

    def test_this_checkout_passes(self):
        self.assertEqual(check.main(["--root", str(ROOT)]), 0)


if __name__ == "__main__":
    unittest.main()
