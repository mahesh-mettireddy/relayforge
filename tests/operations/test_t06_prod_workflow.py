"""FEAT-002: wiring of the production-path T06 job (ci-t06). The live suite runs only in GitHub Actions; these checks run everywhere."""
import ast
import re
import subprocess
import sys

from conftest import ROOT

WF = (ROOT / ".github/workflows/ci-t06.yml").read_text(encoding="utf-8")
COMPOSE = (ROOT / "deploy/compose/compose.yml").read_text(encoding="utf-8")
ROLES_SH = (ROOT / "deploy/postgres/01-roles.sh").read_text(encoding="utf-8")
LIVE = ROOT / "tests/operations/live/test_t06_production_roles.py"


def service(name: str) -> str:
    return re.search(rf"(?ms)^  {name}:\n(.*?)(?=^  \S|^\S|\Z)", COMPOSE).group(1)


def live_test_count() -> int:
    tree = ast.parse(LIVE.read_text(encoding="utf-8"))
    total = 0
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
            total += 2 if any(a.arg == "db" for a in node.args.args) else 1
    return total


def test_rf_backup_credentials_reach_postgres_only():
    assert "pg_backup" in service("postgres")
    for name in ("api", "relay", "worker", "gateway", "migrate", "caddy", "frontend"):
        assert "pg_backup" not in service(name), name


def test_only_rf_backup_is_created_with_bypassrls():
    creates = [ln for ln in ROLES_SH.splitlines() if ln.startswith("CREATE ROLE")]
    assert [ln for ln in creates if "BYPASSRLS" in ln.replace("NOBYPASSRLS", "")] == [ln for ln in creates if "rf_backup" in ln]
    assert all("SUPERUSER" not in ln.replace("NOSUPERUSER", "") for ln in creates)
    for role in ("rf_api", "rf_worker", "rf_relay", "rf_grader"):
        line = next(ln for ln in creates if f" {role} " in ln)
        assert "BYPASSRLS" not in line and "CREATEROLE" not in line


def test_t06_uses_the_compose_postgres_image_and_the_production_init_script():
    image = re.search(r"image: (postgres:\S+)", service("postgres")).group(1)
    assert image == "postgres:16.6-bookworm"
    assert image in WF
    assert "deploy/postgres/01-roles.sh:/docker-entrypoint-initdb.d/01-roles.sh:ro" in WF
    assert "POSTGRES_USER=rf_admin" in WF and "POSTGRES_PASSWORD_FILE=/run/secrets/pg_admin" in WF
    assert "make_ci_secrets.sh" in WF


def test_t06_workflow_fails_when_the_suite_did_not_run():
    assert 'RF_T06_LIVE: "1"' in WF
    assert f"t06-prod-junit.xml:{live_test_count()}" in WF
    assert "check_junit_executed.py" in WF
    assert "if-no-files-found: error" in WF
    assert "continue-on-error" not in WF


def test_t06_workflow_prints_no_secret_values():
    assert not re.search(r"echo[^\n]*pg_(admin|api|worker|relay|grader|backup)\b[^\n]*\$\(", WF)
    assert "cat .ci-secrets" not in WF


def test_live_suite_is_not_collected_without_the_workflow_switch():
    env = {"PATH": "/usr/bin:/bin"}
    r = subprocess.run([sys.executable, "-m", "pytest", "tests/operations", "--collect-only", "-q", "-p", "no:cacheprovider"],  # noqa: S603
                       capture_output=True, text=True, env=env, cwd=ROOT, check=False)
    assert r.returncode == 0, r.stdout[-400:] + r.stderr[-400:]
    assert "operations/live/" not in r.stdout
    assert "test_t06_prod_workflow.py" in r.stdout


def test_live_suite_covers_the_required_properties():
    names = {n.name for n in ast.parse(LIVE.read_text(encoding="utf-8")).body if isinstance(n, ast.FunctionDef)}
    for needed in ("test_forced_rls_on_every_tenant_table", "test_runtime_roles_are_not_privileged",
                   "test_bypassrls_only_for_rf_backup_and_the_bootstrap_superuser", "test_cross_tenant_denial",
                   "test_relay_has_narrow_grants", "test_grader_is_isolated", "test_runtime_roles_hold_no_sequence_privileges",
                   "test_rf_backup_is_read_only_with_sequence_state_pending_on_pr35", "test_upgrade_keeps_data_and_reaches_head",
                   "test_recovery_mode_events_is_owner_only"):
        assert needed in names, needed


def test_rf_backup_pr35_dependence_is_explicit():
    text = LIVE.read_text(encoding="utf-8")
    assert 'glob("0004_*.py")' in text and "PENDING.append" in text and "PR #35" in text
