"""SBOM generation. Image SBOMs use syft (pinned); lockfile SBOMs are CycloneDX 1.5 JSON built from lockfiles."""
from __future__ import annotations

import json
import tomllib

from .common import PINNED_TOOLS

IMAGES = ["relayforge-api", "relayforge-worker", "relayforge-gateway", "relayforge-caddy"]


def syft_command(image: str, out_path: str) -> list[str]:
    return ["syft", f"docker:{image}", "-o", f"cyclonedx-json={out_path}"]


def tool_version_ok(reported: str, tool: str) -> bool:
    return PINNED_TOOLS[tool] in reported


def components_from_uv(lock_text: str) -> list[dict[str, str]]:
    out = []
    for p in tomllib.loads(lock_text).get("package", []):
        if "version" not in p or p.get("source", {}).get("editable") or p.get("source", {}).get("virtual"):
            continue
        out.append({"type": "library", "name": p["name"], "version": p["version"], "purl": f"pkg:pypi/{p['name'].lower()}@{p['version']}"})
    return out


def components_from_npm(lock_text: str) -> list[dict[str, str]]:
    out = []
    for path, e in json.loads(lock_text).get("packages", {}).items():
        if not path or "version" not in e:
            continue
        name = path.rsplit("node_modules/", 1)[-1]
        out.append({"type": "library", "name": name, "version": e["version"], "purl": f"pkg:npm/{name.replace('@', '%40', 1)}@{e['version']}"})
    return out


def build_bom(subject: str, components: list[dict[str, str]]) -> dict[str, object]:
    comps = sorted(components, key=lambda c: (c["name"], c["version"]))
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {"component": {"type": "application", "name": subject}, "tools": [{"name": "relayforge-ops-sbom"}]},
        "components": comps,
    }
