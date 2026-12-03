"""Tests for scripts/ops/check_runbooks.py and the real runbook set."""
import shutil
import subprocess
import sys
from pathlib import Path

import check_runbooks as cr
import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def repo(tmp_path):
    """Scratch repository: docs/runbooks and deploy/compose are real copies, everything else is linked."""
    r = tmp_path / "repo"
    (r / "docs").mkdir(parents=True)
    shutil.copytree(ROOT / "docs" / "runbooks", r / "docs" / "runbooks")
    for f in (ROOT / "docs").iterdir():
        if f.name != "runbooks":
            (r / "docs" / f.name).symlink_to(f)
    (r / "deploy" / "compose").mkdir(parents=True)
    shutil.copy(ROOT / "deploy" / "compose" / "compose.yml", r / "deploy" / "compose" / "compose.yml")
    for f in (ROOT / "deploy").iterdir():
        if f.name != "compose":
            (r / "deploy" / f.name).symlink_to(f)
    for f in (ROOT / "deploy" / "compose").iterdir():
        if not (r / "deploy" / "compose" / f.name).exists():
            (r / "deploy" / "compose" / f.name).symlink_to(f)
    for top in ("scripts", "backend", "tests", "frontend", "reasoning-worker"):
        (r / top).symlink_to(ROOT / top)
    return r


def edit(repo, name, fn):
    p = repo / "docs" / "runbooks" / name
    p.write_text(fn(p.read_text(encoding="utf-8")), encoding="utf-8")


def test_real_runbooks_pass():
    assert cr.run(ROOT) == []


def test_cli_exit_codes(tmp_path):
    ok = subprocess.run([sys.executable, str(ROOT / "scripts" / "ops" / "check_runbooks.py")], capture_output=True, text=True, cwd=ROOT)  # noqa: S603  # fixed argv: this interpreter running a repo script
    assert ok.returncode == 0 and "0 finding(s)" in ok.stdout
    bad = subprocess.run([sys.executable, str(ROOT / "scripts" / "ops" / "check_runbooks.py"), "--repo", str(tmp_path)], capture_output=True, text=True)  # noqa: S603  # fixed argv: this interpreter running a repo script
    assert bad.returncode == 1 and "README.md: missing" in bad.stdout


def test_all_required_runbooks_are_listed_and_have_sections():
    index = (ROOT / "docs" / "runbooks" / "README.md").read_text(encoding="utf-8")
    assert len(cr.REQUIRED_RUNBOOKS) == 20
    for name in cr.REQUIRED_RUNBOOKS:
        assert f"]({name})" in index
        secs = cr.sections((ROOT / "docs" / "runbooks" / name).read_text(encoding="utf-8"))
        for s in cr.REQUIRED_SECTIONS:
            assert any(k.lower() == s.lower() and v.strip() for k, v in secs.items()), (name, s)


def test_every_runbook_is_unexercised_until_evidence_exists():
    for name in cr.REQUIRED_RUNBOOKS:
        text = (ROOT / "docs" / "runbooks" / name).read_text(encoding="utf-8")
        ex = cr.sections(text)["Exercised"].strip()
        assert ex.startswith("NO"), f"{name} claims it was exercised, add evidence and update this test"


@pytest.mark.parametrize(
    "mutate,expected",
    [
        (lambda t: t.replace("## Recovery", "## Rollback notes"), "missing section 'Recovery'"),
        (lambda t: t.split("## Known limitations")[0] + "## Known limitations\n\n## Exercised\n\nNO.\n", "empty section 'Known limitations'"),
        (lambda t: t.replace("NO. Not run", "YES. Ran", 1), "YES without a link"),
        (lambda t: t.replace("NO. Not run", "Maybe. Ran", 1), "must start with NO or YES"),
        (lambda t: t + "\nThe stack has 99.9% uptime.\n", "unsupported claim"),
        (lambda t: t + "\nRTO of 15 minutes.\n", "unsupported claim"),
        (lambda t: t + "\nIt supports up to 500 concurrent users.\n", "unsupported claim"),
        (lambda t: t + "\nA dash \u2014 here.\n", "em dash"),
        (lambda t: t + "\nSee `scripts/ops/no_such_script.py`.\n", "referenced path does not exist"),
        (lambda t: t.replace("## Commands", "## Commands\n\n```\ndocker compose -f deploy/compose/compose.yml up -d nosuchservice\n```\n", 1), "compose service not in compose.yml: nosuchservice"),
        (lambda t: t.replace("## Commands", "## Commands\n\n```\ndocker compose --profile nosuch ps\n```\n", 1), "compose profile not in compose.yml: nosuch"),
    ],
)
def test_checker_detects_defects(repo, mutate, expected):
    edit(repo, "INSTALL.md", mutate)
    findings = cr.run(repo)
    assert any(expected in f for f in findings), findings


def test_yes_with_existing_evidence_link_is_accepted(repo):
    edit(repo, "INSTALL.md", lambda t: t.replace("NO. Not run against a live stack.", "YES. See [evidence](../evidence/operational-readiness/baseline.md).", 1))
    assert cr.run(repo) == []


def test_unlisted_and_missing_runbooks_are_reported(repo):
    (repo / "docs" / "runbooks" / "DEMO_RESET.md").unlink()
    edit_readme = repo / "docs" / "runbooks" / "README.md"
    edit_readme.write_text(edit_readme.read_text(encoding="utf-8").replace("(INSTALL.md)", "(INSTALL.html)"), encoding="utf-8")
    findings = cr.run(repo)
    assert any("DEMO_RESET.md: missing" in f for f in findings)
    assert any("INSTALL.md: not listed" in f for f in findings)


def test_fence_content_does_not_create_sections():
    text = "## Commands\n\n```\n## Not a heading\n```\n\n## Expected\n\nx\n"
    assert set(cr.sections(text)) == {"Commands", "Expected"}


def test_compose_model_reads_services_and_profiles():
    services, profiles = cr.compose_model(ROOT / "deploy" / "compose" / "compose.yml")
    assert {"postgres", "temporal", "gateway", "caddy", "worker", "migrate"} <= services
    assert {"demo", "app", "dev", "production"} <= profiles


def test_compose_refs_parsing():
    assert cr.compose_refs("docker compose -f deploy/compose/compose.yml --profile app run --rm migrate") == (["migrate"], ["app"])
    assert cr.compose_refs("docker compose up -d --force-recreate worker") == (["worker"], [])
    assert cr.compose_refs("docker compose logs --tail 100 temporal")[0] == ["temporal"]
    assert cr.compose_refs("docker compose exec -T postgres psql -c x")[0] == ["postgres"]
    assert cr.compose_refs("ls -l") == ([], [])


def test_bench_entry_point_refuses_non_local_target():
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "ops" / "bench" / "run.py"), "reads", "--target-kind", "stub", "--target", "http://example.com"], capture_output=True, text=True)  # noqa: S603  # fixed argv: this interpreter running a repo script
    assert p.returncode == 2 and "not local" in p.stderr
