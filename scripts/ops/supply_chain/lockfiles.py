"""Lockfile consistency: every direct dependency declared in a manifest must resolve in its lockfile."""
from __future__ import annotations

import json
import re
import tomllib


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def check_uv(pyproject_text: str, lock_text: str) -> list[str]:
    """Compare pyproject requirements (and requires-dist recorded in uv.lock) with locked packages."""
    findings: list[str] = []
    proj = tomllib.loads(pyproject_text)
    lock = tomllib.loads(lock_text)
    pkgs = {norm(p["name"]): p for p in lock.get("package", [])}
    root = pkgs.get(norm(proj["project"]["name"]))
    if root is None:
        return [f"uv.lock has no root package {proj['project']['name']}"]

    def req_name(spec: str) -> str:
        return norm(re.split(r"[\s\[<>=!~;(]", spec.strip(), maxsplit=1)[0])

    declared = {req_name(d) for d in proj["project"].get("dependencies", [])}
    for extra in proj["project"].get("optional-dependencies", {}).values():
        declared |= {req_name(d) for d in extra}
    for group in proj.get("dependency-groups", {}).values():
        declared |= {req_name(d) for d in group if isinstance(d, str)}
    for name in sorted(declared):
        if name not in pkgs:
            findings.append(f"uv.lock: declared dependency {name} is not locked")
    meta = root.get("metadata", {})
    locked_req = {norm(r["name"]): r.get("specifier", "") for r in meta.get("requires-dist", [])}
    locked_req.update({norm(r["name"]): r.get("specifier", "") for g in meta.get("requires-dev", {}).values() for r in g})
    for spec in proj["project"].get("dependencies", []):
        n = req_name(spec)
        if n not in locked_req:
            findings.append(f"uv.lock metadata is stale: {n} missing from requires-dist")
    for n in sorted(set(locked_req) - declared):
        findings.append(f"uv.lock metadata is stale: {n} no longer declared in pyproject")
    for n, p in pkgs.items():
        src = p.get("source", {})
        if "registry" in src and not (p.get("sdist") or p.get("wheels")):
            findings.append(f"uv.lock: {n} has no artifacts with hashes")
    return findings


def check_npm(package_text: str, lock_text: str) -> list[str]:
    findings: list[str] = []
    pkg = json.loads(package_text)
    lock = json.loads(lock_text)
    packages = lock.get("packages", {})
    root = packages.get("", {})
    for section in ("dependencies", "devDependencies"):
        if pkg.get(section, {}) != root.get(section, {}):
            findings.append(f"package-lock root {section} differs from package.json")
        for name in pkg.get(section, {}):
            if f"node_modules/{name}" not in packages:
                findings.append(f"package-lock: {name} is not locked")
    for path, entry in packages.items():
        if path and not entry.get("link") and not entry.get("inBundle") and not entry.get("integrity"):
            findings.append(f"package-lock: {path} has no integrity hash")
        resolved = entry.get("resolved", "")
        if resolved and not resolved.startswith("https://"):
            findings.append(f"package-lock: {path} resolves over a non-https URL")
    return findings
