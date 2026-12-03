"""Image content verification for the supply-chain workflow (INV-20 and the production-image contract).

Usage: verify_image_content.py <role> <image>, role in api, relay, worker, frontend, caddy, gateway.
The image filesystem is exported (`docker create` + `docker export`) and its member names are checked:
  * no tests, evals, examples, fixtures, docs, specs or scripts at the image root or under /app (reuses check_image_contents),
  * no secrets or VCS data (.env*, .ci-secrets, private keys, .git, .npmrc, .netrc, .pypirc) outside installed packages,
  * no Python dev dependencies (pytest, hypothesis, ruff, mypy, import-linter, pytest-asyncio, type stubs),
  * the spaCy model and spaCy itself are present in the worker image and absent from api and relay images.
Exit codes: 0 verified, 1 findings, 2 the check could not run (never read as a pass).
"""
from __future__ import annotations

import pathlib
import re
import subprocess
import sys
import tarfile
from collections.abc import Iterable

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import check_image_contents as cic  # noqa: E402

ROLES = ("api", "relay", "worker", "frontend", "caddy", "gateway")
EXTRA_FORBIDDEN_ROOTS = ("/docs", "/specs", "/scripts", "/app/docs", "/app/specs", "/app/scripts", "/app/backend/tests")
SECRET_NAME = re.compile(
    r"(^|/)(\.ci-secrets|\.git|\.env(\..*)?|id_rsa|id_ed25519|\.npmrc|\.netrc|\.pypirc|pg_(admin|api|worker|relay|grader|backup))(/|$)")
SITE = re.compile(r"/site-packages/([^/]+)/")
DEV_DIST = re.compile(
    r"^(pytest|pytest_asyncio|pytest_cov|hypothesis|ruff|mypy|mypy_extensions|import_linter|importlinter|types_[a-z0-9_]+)-[0-9][^/]*\.dist-info$", re.I)
MODEL_DIST = re.compile(r"^en_core_web_sm-[0-9][^/]*\.dist-info$")
SPACY_DIST = re.compile(r"^spacy-[0-9][^/]*\.dist-info$")


def check_names(role: str, names: Iterable[str]) -> list[str]:
    """Pure check over tar member names. Returns findings, empty when the image content is acceptable."""
    if role not in ROLES:
        raise ValueError(f"unknown role {role}")
    names = list(names)
    findings: list[str] = []
    dists: set[str] = set()
    for name in names:
        path = cic.normalize(name)
        if any(path == f or path.startswith(f + "/") for f in cic.FORBIDDEN + EXTRA_FORBIDDEN_ROOTS):
            findings.append(f"{role}: forbidden path {path}")
            continue
        m = SITE.search(path)
        if m:
            dists.add(m.group(1))
            continue  # third-party packages may ship any file names; only their identity is judged
        if "/node_modules/" in path:
            continue
        if SECRET_NAME.search(path):
            findings.append(f"{role}: secret or VCS path {path}")
    if role in ("api", "relay", "worker"):
        findings += [f"{role}: dev dependency {d}" for d in sorted(dists) if DEV_DIST.match(d)]
        has_model = any(MODEL_DIST.match(d) for d in dists)
        has_spacy = any(SPACY_DIST.match(d) for d in dists)
        if role == "worker":
            if not has_model:
                findings.append("worker: spaCy model en_core_web_sm is missing")
            if not has_spacy:
                findings.append("worker: spacy is missing")
        else:
            if has_model:
                findings.append(f"{role}: spaCy model must not be in this image")
            if has_spacy:
                findings.append(f"{role}: spacy must not be in this image")
        if not dists:
            findings.append(f"{role}: no installed Python packages found (wrong image?)")
    if role == "frontend" and not any(cic.normalize(n).startswith("/usr/share/nginx/html/") for n in names):
        findings.append("frontend: no built assets under /usr/share/nginx/html")
    return findings


def export_names(image: str) -> list[str]:
    created = subprocess.run(["docker", "create", image], capture_output=True, text=True, check=False)  # noqa: S603,S607
    if created.returncode != 0:
        raise RuntimeError(f"{image}: image not found ({created.stderr.strip()})")
    cid = created.stdout.strip()
    try:
        with subprocess.Popen(["docker", "export", cid], stdout=subprocess.PIPE) as export:  # noqa: S603,S607
            assert export.stdout is not None  # noqa: S101
            names = list(cic.tar_member_names(export.stdout))
            while export.stdout.read(1 << 20):
                pass
            if export.wait() != 0:
                raise RuntimeError(f"{image}: docker export failed")
            return names
    finally:
        subprocess.run(["docker", "rm", cid], capture_output=True, check=False)  # noqa: S603,S607


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ROLES:
        print(__doc__)
        return 2
    role, image = argv
    try:
        names = export_names(image)
    except (RuntimeError, tarfile.TarError) as exc:
        print(f"NOT RUN: {exc}")
        return 2
    if len(names) < 10:
        print(f"NOT RUN: only {len(names)} members exported from {image}")
        return 2
    findings = check_names(role, names)
    for f in findings:
        print("FAIL", f)
    print(f"{role} ({image}): {len(names)} members, {len(findings)} findings")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
