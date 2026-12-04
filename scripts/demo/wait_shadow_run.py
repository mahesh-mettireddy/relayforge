"""Waits for the demo shadow run started by `ensure-demo-workspace --start-shadow-run` to reach a terminal state.

  wait_shadow_run.py --provisioning .demo/provisioning.json --base-url http://localhost:8080 --timeout 300

Reads the run id from the provisioning JSON, logs in as the demo operator (E2E_USER and E2E_PASSWORD from the
environment, never printed, never an argument) and polls GET /v1/runs/{id} until the status is terminal or the
timeout passes. Prints `run_id=<id>`, `status=<status>`, `status_reason=<reason>` when the run has one, and `url=<base>/runs/<id>`.
Exit codes: 0 COMPLETED, 3 the run id is missing, the run did not finish in time or it ended in another terminal state,
2 usage or login failure.
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import uuid
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
from check_ci_identity import login

TERMINAL = frozenset({"COMPLETED", "FAILED", "DENIED", "CANCELLED", "EXPIRED", "NEEDS_RECONCILIATION"})
RUN_ID_KEYS = ("shadow_run_id", "run_id")


def find_run_id(doc: Any) -> str | None:
    """The first UUID stored under shadow_run_id or run_id, searched depth first through the provisioning result."""
    if isinstance(doc, dict):
        for key in RUN_ID_KEYS:
            value = doc.get(key)
            if isinstance(value, str):
                try:
                    return str(uuid.UUID(value))
                except ValueError:
                    pass
        for value in doc.values():
            found = find_run_id(value)
            if found:
                return found
    elif isinstance(doc, list):
        for value in doc:
            found = find_run_id(value)
            if found:
                return found
    return None


def main(argv: list) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--provisioning", required=True)
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--interval", type=float, default=3.0)
    args = ap.parse_args(argv)
    base = args.base_url.rstrip("/")
    with open(args.provisioning, encoding="utf-8") as handle:
        run_id = find_run_id(json.load(handle))
    if not run_id:
        print("demo: the provisioning result names no shadow run", file=sys.stderr)
        return 3
    print(f"run_id={run_id}")
    print(f"url={base}/runs/{run_id}")
    user, password = os.environ.get("E2E_USER", ""), os.environ.get("E2E_PASSWORD", "")
    if not user or not password:
        print("demo: E2E_USER and E2E_PASSWORD are required", file=sys.stderr)
        return 2
    try:
        opener, _ = login(base, user, password)
    except SystemExit as err:
        print(f"demo: {err}", file=sys.stderr)
        return 2
    deadline = time.monotonic() + args.timeout
    status = "UNKNOWN"
    reason = ""
    while time.monotonic() < deadline:
        try:
            with opener.open(f"{base}/v1/runs/{run_id}", timeout=15) as response:
                body = json.load(response)
            status = str(body.get("status", "UNKNOWN")) if isinstance(body, dict) else "UNKNOWN"
            reason = str(body.get("status_reason") or "") if isinstance(body, dict) else ""
        except (urllib.error.URLError, OSError, ValueError):
            status = "UNREACHABLE"
        if status in TERMINAL:
            break
        time.sleep(args.interval)
    print(f"status={status}")
    if reason:
        print(f"status_reason={reason}")
    return 0 if status == "COMPLETED" else 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
