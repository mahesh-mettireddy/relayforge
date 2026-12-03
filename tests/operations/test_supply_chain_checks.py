"""TASK-49: lockfile, fixture, gitleaks, config and gate-review checks."""
import json
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts" / "ops"))
from supply_chain import checks, lockfiles  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]


def test_repo_lockfiles_are_consistent():
    assert lockfiles.check_uv((REPO / "backend/pyproject.toml").read_text(), (REPO / "backend/uv.lock").read_text()) == []
    for d in ("frontend", "reasoning-worker"):
        assert lockfiles.check_npm((REPO / d / "package.json").read_text(), (REPO / d / "package-lock.json").read_text()) == []


def test_npm_detects_unlocked_and_unhashed():
    pkg = json.dumps({"dependencies": {"a": "^1"}})
    lock = json.dumps({"packages": {"": {"dependencies": {"a": "^1"}}, "node_modules/b": {"version": "1", "resolved": "http://x/b.tgz"}}})
    out = lockfiles.check_npm(pkg, lock)
    assert any("a is not locked" in f for f in out)
    assert any("no integrity" in f for f in out) and any("non-https" in f for f in out)


def test_npm_detects_root_drift():
    pkg = json.dumps({"dependencies": {"a": "^2"}})
    lock = json.dumps({"packages": {"": {"dependencies": {"a": "^1"}}, "node_modules/a": {"version": "1.0.0", "integrity": "sha512-x"}}})
    assert any("differs" in f for f in lockfiles.check_npm(pkg, lock))


def test_uv_detects_missing_package():
    proj = '[project]\nname="p"\ndependencies=["foo>=1","bar"]\n'
    lock = 'version=1\n[[package]]\nname="p"\nversion="0"\n[package.metadata]\nrequires-dist=[{name="foo",specifier=">=1"}]\n[[package]]\nname="foo"\nversion="1"\nsource={registry="x"}\nwheels=[{url="u"}]\n'
    out = lockfiles.check_uv(proj, lock)
    assert any("bar is not locked" in f for f in out) and any("bar missing from requires-dist" in f for f in out)


def test_fixture_exclusion_reuses_image_scan():
    di = (REPO / ".dockerignore").read_text()
    assert checks.check_fixture_exclusion(di) == []
    assert checks.check_fixture_exclusion("docs\n")  # tests, evals, ... missing
    out = checks.check_fixture_exclusion(di, {"img": ["app/tests/x.py"]})
    assert out == ["img: contains app/tests/x.py"]


def test_repo_gitleaks_config_is_clean_and_report_only():
    fixtures = {"tests/fixtures/service_token_vectors.json"}
    rep = checks.review_gitleaks((REPO / ".gitleaks.toml").read_text(), fixtures)
    assert rep["findings"] == []
    assert checks.validate_fixture_is_synthetic((REPO / "tests/fixtures/service_token_vectors.json").read_text()) == []


def test_gitleaks_review_flags_weak_config():
    cfg = '[extend]\nuseDefault=false\n[[allowlists]]\npaths=[\'\'\'.*\'\'\']\nregexes=[\'\'\'x\'\'\']\n'
    out = checks.review_gitleaks(cfg, set())["findings"]
    assert len(out) >= 4


def test_fixture_with_private_key_is_flagged():
    assert checks.validate_fixture_is_synthetic('{"k": "-----BEGIN PRIVATE KEY-----"}')


def test_config_validation():
    assert checks.validate_config("  image: postgres:16\n  image: relayforge-api\n", "A_DIR=/x\nTOKEN=changeme\n") == []
    out = checks.validate_config("  image: foo:latest\n  image: bar\n", "API_TOKEN=abc123\n")
    assert len(out) == 3


def test_gate_review_reports_known_weaknesses_and_renames():
    policy = json.dumps({"stages": {"ci-fast/docs": {}, "ci-fast/gone": {}, "nope/x": {}}})
    wf = {"ci-fast": "name: ci-fast\njobs:\n  docs:\n    continue-on-error: true\n    runs-on: x\n"}
    out = checks.review_release_gate(policy, wf, 'api("actions/runs?head_sha=1&per_page=100")', "")
    joined = "\n".join(out)
    for needle in ("renamed or removed", "no workflow file", "continue-on-error", "JUnit", "pagination", "tests/operations"):
        assert needle in joined


def test_path_only_gitleaks_allowlist_is_a_warning_and_narrow_form_is_clean():
    path_only = "[extend]\nuseDefault=true\n[[allowlists]]\ndescription='d'\npaths=['''a\\.json''']\n"
    rep = checks.review_gitleaks(path_only, {"a.json"})
    assert rep["findings"] == [] and "silences every rule" in rep["warnings"][0]
    narrow = path_only + "regexes=['''eyJ[A-Za-z0-9_-]+''']\ncondition='AND'\n"
    rep = checks.review_gitleaks(narrow, {"a.json"})
    assert rep["findings"] == [] and rep["warnings"] == []
    loose = path_only + "regexes=['''x''']\n"
    assert any("condition" in f for f in checks.review_gitleaks(loose, {"a.json"})["findings"])


def test_repo_gitleaks_config_path_only_warning_is_reported():
    rep = checks.review_gitleaks((REPO / ".gitleaks.toml").read_text(), {"tests/fixtures/service_token_vectors.json"})
    assert rep["warnings"], "C-16 stays visible until the config owner narrows the allowlist (INTEGRATION_FINDINGS.md)"


@pytest.mark.parametrize("secret", ["ghp_" + "a" * 30, "sk-" + "b" * 24, "AKIA" + "C" * 16, "xoxb-" + "1" * 12])
def test_fixture_with_provider_token_shape_is_flagged(secret):
    assert checks.validate_fixture_is_synthetic(f'{{"k": "{secret}"}}')
