"""Verify that every required Compose service is really up. Fails on a missing, stopped or unhealthy service.

Long-running services must be `running`, and `healthy` when they define a healthcheck. One-shot services
must have `exited` with code 0. A required service that is absent from the stack is a hard failure, so a
profile that silently lacks the app can never pass. Reads `docker compose ps --all --format json`.
"""
import argparse
import json
import subprocess
import sys


def parse_ps(text: str) -> list[dict]:
    """`docker compose ps --format json` prints a JSON array or one JSON object per line, by version."""
    text = text.strip()
    if not text:
        return []
    if text.startswith("["):
        return json.loads(text)
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def evaluate(rows: list[dict], running: list[str], oneshots: list[str]) -> list[str]:
    """Return one finding per violated expectation. An empty list means the stack is as required."""
    by_service: dict[str, list[dict]] = {}
    for row in rows:
        by_service.setdefault(row.get("Service", ""), []).append(row)
    findings: list[str] = []
    for svc in running:
        found = by_service.get(svc)
        if not found:
            findings.append(f"{svc}: required service is not part of the running stack")
            continue
        for row in found:
            if row.get("State") != "running":
                findings.append(f"{svc}: state is {row.get('State')!r}, need 'running'")
            elif row.get("Health") not in (None, "", "healthy"):
                findings.append(f"{svc}: health is {row.get('Health')!r}, need 'healthy'")
    for svc in oneshots:
        found = by_service.get(svc)
        if not found:
            findings.append(f"{svc}: required one-shot service has no container")
            continue
        for row in found:
            if row.get("State") != "exited" or row.get("ExitCode") != 0:
                findings.append(f"{svc}: one-shot is {row.get('State')!r} with exit code {row.get('ExitCode')!r}, need exited 0")
    return findings


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--running", nargs="+", required=True)
    ap.add_argument("--oneshot", nargs="*", default=[])
    args = ap.parse_args()
    # Fixed argv, no shell.
    out = subprocess.run(["docker", "compose", "ps", "--all", "--format", "json"], check=True, capture_output=True, text=True).stdout  # noqa: S603, S607
    findings = evaluate(parse_ps(out), args.running, args.oneshot)
    for f in findings:
        print(f"::error::{f}")
    if findings:
        return 1
    print(f"stack verified: {len(args.running)} long-running and {len(args.oneshot)} one-shot services")
    return 0


if __name__ == "__main__":
    sys.exit(main())
