"""Vulnerability scan wrappers. Commands never carry ignore or suppression flags; any finding fails."""
from __future__ import annotations

import json

FORBIDDEN_FLAGS = (
    "--ignore-vuln", "--ignorefile", "--ignore-unfixed", "--ignore-policy", "--ignores", "--skip-dirs",
    "--exit-zero", "--severity", "--only-fixed", "--audit-level", "--omit", "--vex", ".trivyignore", ".grype",
)


def pip_audit_command(requirements: str) -> list[str]:
    return ["pip-audit", "--strict", "--format", "json", "--requirement", requirements, "--no-deps", "--disable-pip"]


def npm_audit_command() -> list[str]:
    return ["npm", "audit", "--json"]


def trivy_command(image: str) -> list[str]:
    return ["trivy", "image", "--exit-code", "1", "--format", "json", image]


def grype_command(image: str) -> list[str]:
    return ["grype", image, "--fail-on", "negligible", "-o", "json"]


def assert_no_suppression(cmd: list[str]) -> None:
    for arg in cmd:
        if any(arg == f or arg.startswith(f + "=") or arg.endswith(f) for f in FORBIDDEN_FLAGS):
            raise ValueError(f"suppression flag not allowed: {arg}")


def count_pip_audit(text: str) -> int:
    data = json.loads(text)
    return sum(len(d.get("vulns", [])) for d in data.get("dependencies", []))


def count_npm_audit(text: str) -> int:
    data = json.loads(text)
    meta = data.get("metadata", {}).get("vulnerabilities")
    if meta is None:
        raise ValueError("npm audit output has no metadata.vulnerabilities (fetch failed?)")
    return sum(v for k, v in meta.items() if k != "total")
