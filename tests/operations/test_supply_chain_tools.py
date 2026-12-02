"""TASK-49: SBOM, vulnerability wrapper, licence and clean-clone tools."""
import json
import pathlib
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts" / "ops"))
from supply_chain import clean_clone, licences, sbom, vulnscan  # noqa: E402
from supply_chain.common import PINNED_TOOLS, check_image_contents, release_gate  # noqa: E402


def test_reuses_ci_modules():
    assert check_image_contents.__file__.endswith("scripts/ci/check_image_contents.py")
    assert release_gate.__file__.endswith("scripts/ci/release_gate.py")


def test_pins_are_exact_versions():
    assert all(v.count(".") == 2 and v[0].isdigit() for v in PINNED_TOOLS.values())
    assert sbom.tool_version_ok("syft 1.18.1", "syft") and not sbom.tool_version_ok("syft 1.0.0", "syft")


def test_sbom_from_lockfiles():
    npm = json.dumps({"packages": {"": {}, "node_modules/@s/a": {"version": "2.0.0"}, "node_modules/z": {"version": "1"}}})
    comps = sbom.components_from_npm(npm)
    assert [c["name"] for c in comps] == ["@s/a", "z"] and comps[0]["purl"] == "pkg:npm/%40s/a@2.0.0"
    uv = 'version=1\n[[package]]\nname="Foo"\nversion="1.0"\n[[package]]\nname="me"\nsource={editable="."}\n'
    assert sbom.components_from_uv(uv)[0]["purl"] == "pkg:pypi/foo@1.0"
    bom = sbom.build_bom("x", comps)
    assert bom["bomFormat"] == "CycloneDX" and len(bom["components"]) == 2


def test_syft_command_targets_each_image():
    assert sbom.syft_command("relayforge-api", "o.json")[:2] == ["syft", "docker:relayforge-api"]
    assert set(sbom.IMAGES) == set(check_image_contents.IMAGES)


@pytest.mark.parametrize("cmd", [
    vulnscan.pip_audit_command("r.txt"), vulnscan.npm_audit_command(), vulnscan.trivy_command("i"), vulnscan.grype_command("i"),
])
def test_scan_commands_have_no_suppression(cmd):
    vulnscan.assert_no_suppression(cmd)


@pytest.mark.parametrize("flag", ["--ignore-vuln", "--ignore-vuln=X", "--ignore-unfixed", "--exit-zero", "--audit-level=high", ".trivyignore"])
def test_suppression_flags_rejected(flag):
    with pytest.raises(ValueError):
        vulnscan.assert_no_suppression(["tool", flag])


def test_audit_parsers():
    assert vulnscan.count_pip_audit(json.dumps({"dependencies": [{"vulns": [{}, {}]}, {"vulns": []}]})) == 2
    assert vulnscan.count_npm_audit(json.dumps({"metadata": {"vulnerabilities": {"low": 1, "critical": 2, "total": 3}}})) == 3
    with pytest.raises(ValueError):
        vulnscan.count_npm_audit("{}")


def test_licences_and_notices():
    rows = licences.npm_inventory(json.dumps({"packages": {"": {}, "node_modules/a": {"version": "1", "license": "MIT"}, "node_modules/b": {"version": "2"}, "node_modules/c": {"version": "3", "license": "GPL-3.0"}}}))
    fl = licences.flag(rows)
    assert [r["name"] for r in fl["unknown"]] == ["b"] and [r["name"] for r in fl["copyleft"]] == ["c"]
    text = licences.render_notices(rows)
    assert "| npm | a | 1 | MIT |" in text and "UNKNOWN" in text
    assert licences.python_inventory({"definitely-not-installed-xyz"})[0]["licence"] == "UNKNOWN"


GIT = shutil.which("git") or pytest.fail("git executable not found on PATH")


def _git(args, cwd):
    subprocess.run([GIT, *args], cwd=cwd, check=True, capture_output=True)  # noqa: S603  # absolute git path, fixed test args


def _head(cwd):
    return subprocess.run([GIT, "rev-parse", "HEAD"], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()  # noqa: S603  # absolute git path, fixed args


def test_clean_clone_builds_only_tracked_files(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    _git(["init", "-q"], src)
    _git(["config", "user.email", "t@example.invalid"], src)
    _git(["config", "user.name", "t"], src)
    (src / "tracked.txt").write_text("x")
    _git(["add", "tracked.txt"], src)
    _git(["commit", "-qm", "c"], src)
    (src / "untracked.txt").write_text("only in working tree")
    sha = _head(src)
    py = sys.executable
    ok = clean_clone.verify(str(src), sha, [[py, "-c", "import os; assert os.path.exists('tracked.txt')"]])
    assert ok == []
    bad = clean_clone.verify(str(src), sha, [[py, "-c", "import os; assert os.path.exists('untracked.txt')"]])
    assert bad and "exited 1" in bad[0]
    assert clean_clone.verify(str(src), "0" * 40, [])  # unknown commit fails


def test_clean_clone_accepts_relative_repo_path(tmp_path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    _git(["init", "-q"], src)
    _git(["config", "user.email", "t@example.invalid"], src)
    _git(["config", "user.name", "t"], src)
    (src / "f").write_text("x")
    _git(["add", "f"], src)
    _git(["commit", "-qm", "c"], src)
    sha = _head(src)
    monkeypatch.chdir(src)
    assert clean_clone.verify(".", sha, []) == []
