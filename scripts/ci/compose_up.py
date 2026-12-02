"""Start the Compose stack in two stages (no exit-code masking).

`docker compose up --wait` treats an exited container as a failure, even with exit code 0, unless a
long-running service awaits it through `service_completed_successfully`. One-shot services are labelled
`relayforge.lifecycle=oneshot`. Stage 1 starts every long-running service with --wait (this also runs the
one-shots they depend on). Stage 2 runs each remaining one-shot to completion and fails on a non-zero exit.

Uses COMPOSE_FILE and COMPOSE_PROFILES from the environment, like the workflows.
"""
import argparse
import json
import subprocess
import sys

LABEL = "relayforge.lifecycle"


def plan(model: dict) -> tuple[list[str], list[str]]:
    """Return (long_running, deferred_oneshots) for a rendered Compose model."""
    svcs = model.get("services", {})
    oneshots = [s for s, d in svcs.items() if (d.get("labels") or {}).get(LABEL) == "oneshot"]
    long_running = [s for s in svcs if s not in oneshots]
    started = set(long_running)
    todo = list(long_running)
    while todo:
        for dep in (svcs[todo.pop()].get("depends_on") or {}):
            if dep in svcs and dep not in started:
                started.add(dep)
                todo.append(dep)
    return long_running, [s for s in oneshots if s not in started]


def compose(*args: str, capture: bool = False) -> subprocess.CompletedProcess[str]:
    # Fixed argv (no shell); only service names from the repo's own Compose file are interpolated.
    return subprocess.run(["docker", "compose", *args], check=True, capture_output=capture, text=True)  # noqa: S603, S607


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wait-timeout", default="600")
    args = ap.parse_args()
    long_running, deferred = plan(json.loads(compose("config", "--format", "json", capture=True).stdout))
    compose("up", "-d", "--build", "--wait", "--wait-timeout", args.wait_timeout, *long_running)
    for svc in deferred:
        compose("run", "--rm", "--no-deps", "-T", svc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
