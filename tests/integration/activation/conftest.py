"""Fixtures of the evaluation integration suite (TASK-28, TASK-37): the production-schema database of the security suite
(real roles, real RLS) and the shared evaluation helpers. A missing database is an error, never a skip."""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tests" / "security"))
sys.path.insert(0, str(ROOT / "tests" / "fixtures"))

_spec = importlib.util.spec_from_file_location("security_conftest", ROOT / "tests" / "security" / "conftest.py")
assert _spec and _spec.loader
_sec = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_sec)
env = _sec.env
fresh = _sec.fresh
