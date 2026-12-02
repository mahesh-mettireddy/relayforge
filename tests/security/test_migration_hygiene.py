"""Static checks on migrations and persistence code (DATA-RLS-03, DATA-RLS-08, DATA-ROL-03). No database needed."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "backend"
MIGRATION_FILES = sorted((ROOT / "migrations").rglob("*.sql")) + sorted((ROOT / "migrations" / "versions").glob("*.py"))
SOURCE_FILES = sorted((ROOT / "src").rglob("*.py"))


def test_there_are_migration_files_to_check():
    assert len(MIGRATION_FILES) >= 6


def _code(path: Path) -> str:
    """The file without SQL comment lines."""
    return "\n".join(line for line in path.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("--"))


def test_no_security_definer_function_in_migrations():
    for path in MIGRATION_FILES:
        assert not re.search(r"security\s+definer", _code(path), re.I), path


def test_no_password_or_secret_literal_in_migrations():
    for path in MIGRATION_FILES:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\bPASSWORD\s+'", text, re.I), path
        assert not re.search(r"(secret|token|api[_-]?key)\s*=\s*['\"][A-Za-z0-9+/]{16,}", text, re.I), path


def test_no_session_level_tenant_setting_in_application_code():
    """DATA-RLS-03: set_config(..., true) inside a transaction only. A session SET or is_local = false is forbidden."""
    for path in SOURCE_FILES:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\bSET\s+(SESSION\s+|LOCAL\s+)?app\.", text), path
        for call in re.findall(r"set_config\([^)]*\)", text):
            if "app." in call:
                assert call.rstrip(")").endswith("true"), f"{path}: {call}"


def test_upgrade_scripts_never_weaken_rls_or_create_privileged_roles():
    for path in (ROOT / "migrations" / "sql").glob("*.sql"):
        text = _code(path)
        assert not re.search(r"DISABLE\s+TRIGGER|NO\s+FORCE|DISABLE\s+ROW\s+LEVEL|ALTER\s+ROLE|(?<!NO)SUPERUSER", text, re.I), path
        assert not re.search(r"CREATE\s+ROLE[^;]*(?<!NO)BYPASSRLS", text, re.I), path
