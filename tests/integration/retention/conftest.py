"""Fixtures of the retention integration suite (T25 part, TASK-46, ci-integration).

Reuses the database fixtures of the security suite (real PostgreSQL, PRODUCTION Alembic revisions, roles with random
passwords, synthetic tenants). RELAYFORGE_TEST_ADMIN_DSN is required: a missing variable is an error, not a skip.
"""

import importlib.util
import sys
from pathlib import Path

SECURITY = Path(__file__).resolve().parents[2] / "security"
sys.path.insert(0, str(SECURITY))  # dbseed, dbutil

_spec = importlib.util.spec_from_file_location("rf_security_db_fixtures", SECURITY / "conftest.py")
assert _spec is not None and _spec.loader is not None
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

env = _mod.env
fresh = _mod.fresh
