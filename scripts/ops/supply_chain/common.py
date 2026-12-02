"""Shared helpers: repo paths, reuse of scripts/ci modules, pinned tool versions."""
from __future__ import annotations

import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[3]
CI_DIR = REPO / "scripts" / "ci"
if str(CI_DIR) not in sys.path:
    sys.path.insert(0, str(CI_DIR))

import check_image_contents  # noqa: E402,F401  (reused, not duplicated)
import release_gate  # noqa: E402,F401

# Pinned scanner versions. Changing a pin is a reviewed change; the CLI never installs "latest".
PINNED_TOOLS = {
    "syft": "1.18.1",
    "cyclonedx-py": "6.1.1",  # PyPI package cyclonedx-bom
    "pip-audit": "2.7.3",
    "trivy": "0.58.1",
    "grype": "0.86.1",
    "gitleaks": "8.30.1",  # same pin as .github/workflows/ci-security.yml
}

LOCKFILES = {
    "backend": "backend/uv.lock",
    "frontend": "frontend/package-lock.json",
    "reasoning-worker": "reasoning-worker/package-lock.json",
}
