#!/usr/bin/env python3
"""Checks the runbooks in docs/runbooks (TASK-50). Stdlib only, no network, nothing is executed.

For every required runbook it checks:
  * the file exists and is listed in docs/runbooks/README.md,
  * the sections Preconditions, Commands, Expected, Verification, Recovery, Known limitations and Exercised
    exist, in a level 2 heading, each with content,
  * the Exercised section starts with `NO` or with `YES` followed by a link to an evidence file that exists
    (a runbook is never called verified without evidence),
  * no em dash, and no capacity, uptime or recovery-time number stated as a fact,
  * every repository path in backticks under scripts/, deploy/, docs/, backend/, tests/ exists,
  * every `docker compose` service name used in a command exists in deploy/compose/compose.yml, and every
    `--profile` value is a profile of that file.
Exit code 0 when clean, 1 on any finding, 2 on a usage error.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EM_DASH = "\u2014"

REQUIRED_RUNBOOKS = (
    "INSTALL.md",
    "CONFIG_SECRETS.md",
    "MIGRATIONS.md",
    "TEMPORAL_SCHEMA_INIT.md",
    "DEMO_INIT.md",
    "STARTUP_HEALTH.md",
    "OIDC_DEX.md",
    "CONNECTOR_REGISTRATION.md",
    "MODEL_PROVIDER.md",
    "SECRET_ROTATION.md",
    "WORKER_RESTART_RECOVERY.md",
    "TEMPORAL_WORKER_UPGRADE.md",
    "BACKUP_RESTORE.md",
    "RECONCILIATION.md",
    "ROLL_FORWARD_ROLLBACK.md",
    "RETENTION_ERASURE.md",
    "OBSERVABILITY_DEGRADATION.md",
    "CAPACITY_LIMITS.md",
    "INCIDENT_RESPONSE.md",
    "DEMO_RESET.md",
)
REQUIRED_SECTIONS = (
    "Preconditions",
    "Commands",
    "Expected",
    "Verification",
    "Recovery",
    "Known limitations",
    "Exercised",
)
COMPOSE_VERBS = {"up", "down", "logs", "run", "exec", "stop", "start", "restart", "ps", "pull", "build", "rm", "kill"}
PATH_RE = re.compile(r"`((?:scripts|deploy|docs|backend|tests|frontend|reasoning-worker)/[A-Za-z0-9_./-]+)`")
LINK_RE = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")
# Statements of capacity, uptime or recovery time as fact. Plans and "no X is claimed" wording do not match.
CLAIM_RES = (
    re.compile(r"\b\d+(?:\.\d+)?\s*%\s*(?:uptime|availability)", re.I),
    re.compile(r"\b(?:uptime|availability)\s+(?:of|is|was)\s+\d", re.I),
    re.compile(r"\b(?:RTO|RPO)\s*(?:of|is|was|=|:)\s*\d", re.I),
    re.compile(r"\b(?:supports?|handles?|sustains?)\s+(?:up to\s+)?\d[\d,]*\s*(?:concurrent\s+)?(?:users|requests|rps|req/s|streams|runs)", re.I),
)


def sections(text: str) -> dict[str, str]:
    """Maps level 2 heading text to its body."""
    out: dict[str, list[str]] = {}
    current = None
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        m = None if in_fence else re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            current = m.group(1)
            out[current] = []
        elif current is not None:
            out[current].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def compose_model(compose_path: Path) -> tuple[set[str], set[str]]:
    """Service names and profile names from the compose file, by a small indentation scan (no YAML library)."""
    services: set[str] = set()
    profiles: set[str] = set()
    in_services = False
    for line in compose_path.read_text(encoding="utf-8").splitlines():
        if re.match(r"^services:\s*$", line):
            in_services = True
            continue
        if in_services and re.match(r"^\S", line) and not line.startswith("#"):
            in_services = False
        m = re.match(r"^  ([a-z][a-z0-9_-]*):\s*$", line)
        if in_services and m:
            services.add(m.group(1))
        pm = re.match(r"^\s+profiles:\s*\[([^\]]*)\]", line)
        if pm:
            profiles.update(p.strip() for p in pm.group(1).split(",") if p.strip())
    return services, profiles


def fenced_commands(body: str) -> list[str]:
    cmds, in_fence, cur = [], False, ""
    for line in body.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            continue
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.endswith("\\"):
            cur += s[:-1] + " "
            continue
        cmds.append(cur + s)
        cur = ""
    return cmds


def compose_refs(cmd: str) -> tuple[list[str], list[str]]:
    """Returns (services, profiles) used by one `docker compose` command."""
    if "docker compose" not in cmd:
        return [], []
    toks = cmd.split("docker compose", 1)[1].split()
    profiles, services, i, verb = [], [], 0, None
    while i < len(toks):
        t = toks[i]
        if t == "--profile" and i + 1 < len(toks):
            profiles.append(toks[i + 1])
            i += 2
            continue
        if t == "-f" and i + 1 < len(toks):
            i += 2
            continue
        if t in ("|", ">", "<", "&&", ";"):
            break
        if t.startswith("-") or t.startswith("<") or t.startswith("$"):
            i += 1
            continue
        if verb is None:
            verb = t
            i += 1
            continue
        if verb in ("exec", "run"):
            if re.fullmatch(r"[a-z][a-z0-9-]*", t):
                services.append(t)
            break
        if verb in COMPOSE_VERBS and re.fullmatch(r"[a-z][a-z0-9-]*", t):
            services.append(t)
        i += 1
    return services, profiles


def check_file(path: Path, repo: Path, services: set[str], profiles: set[str], listed: bool) -> list[str]:
    rel = path.relative_to(repo).as_posix() if path.is_relative_to(repo) else str(path)
    if not path.exists():
        return [f"{rel}: missing"]
    text = path.read_text(encoding="utf-8")
    findings: list[str] = []
    if not listed:
        findings.append(f"{rel}: not listed in docs/runbooks/README.md")
    if EM_DASH in text:
        findings.append(f"{rel}: contains an em dash")
    secs = sections(text)
    for name in REQUIRED_SECTIONS:
        body = next((v for k, v in secs.items() if k.lower() == name.lower()), None)
        if body is None:
            findings.append(f"{rel}: missing section '{name}'")
        elif not body.strip():
            findings.append(f"{rel}: empty section '{name}'")
    ex = next((v for k, v in secs.items() if k.lower() == "exercised"), "")
    if ex:
        first = ex.strip().splitlines()[0].strip()
        if first.startswith("NO"):
            pass
        elif first.startswith("YES"):
            links = [m.group(1) for m in LINK_RE.finditer(ex)]
            ok = [l for l in links if not re.match(r"^[a-z]+:", l) and (path.parent / l).resolve().exists()]
            if not ok:
                findings.append(f"{rel}: Exercised says YES without a link to an existing evidence file")
        else:
            findings.append(f"{rel}: Exercised must start with NO or YES")
    for rx in CLAIM_RES:
        for m in rx.finditer(text):
            findings.append(f"{rel}: unsupported claim '{m.group(0)}'")
    for m in PATH_RE.finditer(text):
        p = m.group(1).rstrip(".")
        if "<" in p or "*" in p:
            continue
        if not (repo / p).exists():
            findings.append(f"{rel}: referenced path does not exist: {p}")
    cmd_body = "\n".join(v for k, v in secs.items() if k.lower() in ("commands", "recovery", "verification"))
    for cmd in fenced_commands(cmd_body):
        svcs, profs = compose_refs(cmd)
        for s in svcs:
            if s not in services:
                findings.append(f"{rel}: compose service not in compose.yml: {s}")
        for p in profs:
            if p not in profiles:
                findings.append(f"{rel}: compose profile not in compose.yml: {p}")
    return findings


def run(repo: Path) -> list[str]:
    rb = repo / "docs" / "runbooks"
    readme = rb / "README.md"
    findings: list[str] = []
    if not readme.exists():
        return ["docs/runbooks/README.md: missing"]
    index = readme.read_text(encoding="utf-8")
    if EM_DASH in index:
        findings.append("docs/runbooks/README.md: contains an em dash")
    compose = repo / "deploy" / "compose" / "compose.yml"
    services, profiles = compose_model(compose) if compose.exists() else (set(), set())
    if not services:
        findings.append("deploy/compose/compose.yml: no services found")
    for name in REQUIRED_RUNBOOKS:
        findings += check_file(rb / name, repo, services, profiles, listed=f"]({name})" in index)
    return findings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", type=Path, default=REPO)
    args = ap.parse_args(argv)
    findings = run(args.repo)
    for f in findings:
        print(f)
    print(f"{len(findings)} finding(s)")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
