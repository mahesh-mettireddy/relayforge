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
SHA = "b" * 40


def evidence(test: str) -> str:
    return f"{RUN}|{SHA}|ci-security|{test}"


def make_root(tmp: str, rows: list[str], profile: str | None, where: str = "deploy/compose/worker.env") -> str:
    root = pathlib.Path(tmp)
    gate = root / "backend" / "src" / "relayforge" / "forge"
    gate.mkdir(parents=True)
    (gate / "write_gate.py").write_text((ROOT / "backend/src/relayforge/forge/write_gate.py").read_text())
    (root / "docs" / "evidence").mkdir(parents=True)
    (root / "docs" / "evidence" / "status_overrides.csv").write_text("\n".join(["ID,status,evidence", *rows]) + "\n")
    if profile is not None:
        target = root / where
        target.parent.mkdir(parents=True)
        target.write_text(profile)
    return str(root)


class WriteGateCheckTest(unittest.TestCase):
    def run_check(self, rows, profile, where="deploy/compose/worker.env"):
        with tempfile.TemporaryDirectory() as tmp:
            return check.main(["--root", make_root(tmp, rows, profile, where)])

    def test_no_profile_enabling_writes_passes_while_closed(self):
        self.assertEqual(self.run_check([], "RELAYFORGE_TASK_QUEUE=q\n"), 0)

    def test_profile_enabling_writes_fails_while_closed(self):
        self.assertEqual(self.run_check([f"T09,VERIFIED,{RUN}"], "RELAYFORGE_ENABLE_WRITE_CAPABILITY=1\n"), 1)

    def test_a_disabled_flag_is_not_an_enabling_profile(self):
        self.assertEqual(self.run_check([], "RELAYFORGE_ENABLE_WRITE_CAPABILITY=0\n"), 0)

    def test_profile_enabling_writes_passes_when_every_required_test_is_verified(self):
        rows = [f"{t},VERIFIED,{evidence(t)}" for t in ("T09", "T12", "T13", "T14", "T16", "T17", "T22")]
        self.assertEqual(self.run_check(rows, "RELAYFORGE_ENABLE_WRITE_CAPABILITY=true\n"), 0)

    def test_urls_only_in_every_row_do_not_open_the_gate(self):
        rows = [f"{t},VERIFIED,{RUN}" for t in ("T09", "T12", "T13", "T14", "T16", "T17", "T22")]
        self.assertEqual(self.run_check(rows, "RELAYFORGE_ENABLE_WRITE_CAPABILITY=true\n"), 1)

    def test_a_demo_override_or_script_that_enables_writes_fails_while_closed(self):
        enabling = {
            "examples/compose.demo.yml": '    environment:\n      RELAYFORGE_ENABLE_WRITE_CAPABILITY: "true"\n',
            "scripts/demo/up.sh": "docker compose run -e RELAYFORGE_ENABLE_WRITE_CAPABILITY=1 worker\n",
            "scripts/demo/up2.sh": "docker run -e RELAYFORGE_ENABLE_WRITE_CAPABILITY worker\n",
            ".demo/runtime.env": "RELAYFORGE_ENABLE_WRITE_CAPABILITY=on\n",
            "examples/compose.x.yml": "      RELAYFORGE_ENABLE_WRITE_CAPABILITY: ${RELAYFORGE_ENABLE_WRITE_CAPABILITY:-0}\n",
            "examples/compose.y.yml": "    environment:\n      - RELAYFORGE_ENABLE_WRITE_CAPABILITY\n",
        }
        for where, text in enabling.items():
            with self.subTest(where):
                self.assertEqual(self.run_check([], text, where), 1)

    def test_this_checkout_passes(self):
        self.assertEqual(check.main(["--root", str(ROOT)]), 0)


if __name__ == "__main__":
    unittest.main()
