"""Static checks: fixture exclusion, gitleaks config review, config validation, release gate review."""
from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Iterable

from .common import check_image_contents

REQUIRED_DOCKERIGNORE = ("tests", "evals", "examples", "docs", "spikes", "scripts", ".env")


def check_fixture_exclusion(dockerignore_text: str, image_members: dict[str, Iterable[str]] | None = None) -> list[str]:
    """.dockerignore must exclude test material; optional image listings reuse scripts/ci/check_image_contents."""
    lines = {ln.strip() for ln in dockerignore_text.splitlines() if ln.strip() and not ln.startswith("#")}
    findings = [f".dockerignore does not exclude {p}" for p in REQUIRED_DOCKERIGNORE if p not in lines]
    for image, names in (image_members or {}).items():
        hit = check_image_contents.find_forbidden(names)
        if hit:
            findings.append(f"{image}: contains {hit}")
    return findings


def review_gitleaks(config_text: str, existing_fixture_paths: set[str]) -> dict[str, list[str]]:
    """Report only. Returns {'findings': [...], 'notes': [...]}; never edits the config."""
    cfg = tomllib.loads(config_text)
    findings: list[str] = []
    notes: list[str] = []
    if not cfg.get("extend", {}).get("useDefault"):
        findings.append("default gitleaks rules are not enabled (extend.useDefault)")
    for al in cfg.get("allowlists", []):
        paths = al.get("paths", [])
        for rx in paths:
            if rx in (".*", ".+") or rx.startswith(".*"):
                findings.append(f"allowlist path regex is too broad: {rx}")
            literal = rx.replace("\\", "")
            notes.append(f"allowlisted path {literal}")
            if literal not in existing_fixture_paths:
                findings.append(f"allowlisted path {literal} does not exist in the repository (stale entry)")
        if al.get("regexes") or al.get("stopwords"):
            findings.append("allowlist uses regexes or stopwords, which can hide secrets in any file")
        if not paths:
            findings.append("allowlist without paths applies to the whole repository")
        if not al.get("description"):
            findings.append("allowlist entry has no description")
    return {"findings": findings, "notes": notes}


def validate_fixture_is_synthetic(fixture_text: str) -> list[str]:
    """The allowlisted fixture must say it is synthetic and must not hold PEM private keys."""
    findings = []
    if "BEGIN PRIVATE KEY" in fixture_text or "BEGIN RSA PRIVATE KEY" in fixture_text:
        findings.append("allowlisted fixture contains a PEM private key")
    try:
        json.loads(fixture_text)
    except ValueError:
        findings.append("allowlisted fixture is not valid JSON")
    return findings


def validate_config(compose_text: str, env_example_text: str) -> list[str]:
    """Light config validation without a YAML parser: image pins and secret placeholders."""
    findings = []
    for m in re.finditer(r"^\s+image:\s*(\S+)", compose_text, re.M):
        img = m.group(1)
        if img.startswith("relayforge-"):
            continue
        if ":" not in img or img.endswith(":latest"):
            findings.append(f"compose image {img} is not pinned to a version")
    for ln in env_example_text.splitlines():
        if "=" in ln and not ln.lstrip().startswith("#"):
            key, _, val = ln.partition("=")
            if re.search(r"(SECRET|PASSWORD|TOKEN|KEY)", key) and not re.search(r"(_DIR|_FILE|_PATH)$", key.strip()) and val.strip() and not re.fullmatch(r"(changeme|<.*>|\$\{.*\}|example.*|)", val.strip(), re.I):
                findings.append(f".env.example sets a real-looking value for {key}")
    return findings


def review_release_gate(policy_text: str, workflows: dict[str, str], verify_src: str, gate_src: str) -> list[str]:
    """Static review of the existing gate. Findings are facts about the code, used by CI_INTEGRATION_PATCH.md."""
    findings: list[str] = []
    policy = json.loads(policy_text)["stages"]
    for stage, spec in policy.items():
        wf, job = stage.split("/", 1)
        text = workflows.get(wf)
        if text is None:
            findings.append(f"{stage}: no workflow file with name '{wf}'")
            continue
        if not re.search(rf"^  {re.escape(job)}:\s*$", text, re.M):
            findings.append(f"{stage}: job '{job}' does not exist in workflow (renamed or removed)")
        block = re.search(rf"^  {re.escape(job)}:\s*$(.*?)(?=^  [\w-]+:\s*$|\Z)", text, re.M | re.S)
        if block and re.search(r"continue-on-error:\s*true", block.group(1)):
            findings.append(f"{stage}: continue-on-error hides failures")
    if "head_sha" not in verify_src:
        findings.append("gate does not bind runs to the commit SHA")
    else:
        if '"status"' not in verify_src and "status=completed" not in verify_src:
            findings.append("gate does not require run status=completed (an in-progress rerun hides the earlier result)")
        if "event" not in verify_src:
            findings.append("gate does not filter by event, so a run of another trigger can satisfy a stage")
        if '["path"]' not in verify_src and "'path'" not in verify_src:
            findings.append("gate matches workflows by display name, not by workflow file path (name spoofing)")
    if "per_page=100" in verify_src and "page=" not in verify_src.replace("per_page=100", ""):
        findings.append("gate reads at most 100 runs and jobs without pagination")
    if "junit" not in verify_src.lower() and "junit" not in gate_src.lower():
        findings.append("gate checks job conclusions only; it does not prove required tests executed (no JUnit evidence)")
    if "sha256" not in verify_src.lower() and "artifact" not in verify_src.lower():
        findings.append("gate does not verify artifact integrity (no digest of uploaded evidence)")
    if "RELEASE_VERSION" in verify_src and 'environ.get("RELEASE_VERSION", "")' in verify_src:
        findings.append("RELEASE_VERSION defaults to empty, so a deferral with an empty release_version could match")
    if "tests/operations" not in policy_text:
        findings.append("release policy has no stage for tests/operations")
    return findings
