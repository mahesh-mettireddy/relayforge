"""Helpers for the Compose stack suite. Everything goes through `docker compose` or HTTP on the ingress."""

import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

ROOT = Path(__file__).resolve().parents[3]
BASE_URL = os.environ.get("RF_STACK_BASE_URL", "http://localhost:8080")
T = TypeVar("T")


def required() -> bool:
    """True when ci-integration declared this suite mandatory (same variable as scripts/ci/detect.sh)."""
    return bool({"has_compose", "has_integration"} & set(os.environ.get("RF_REQUIRE", "").split()))


def compose(*args: str, check: bool = True, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    # Fixed argv, no shell. COMPOSE_FILE and COMPOSE_PROFILES come from the environment, like the workflow.
    return subprocess.run(  # noqa: S603
        ["docker", "compose", *args], cwd=ROOT, check=check, capture_output=True, text=True, timeout=timeout  # noqa: S607
    )


def ps() -> list[dict]:
    text = compose("ps", "--all", "--format", "json").stdout.strip()
    if not text:
        return []
    return json.loads(text) if text.startswith("[") else [json.loads(line) for line in text.splitlines() if line.strip()]


def psql(sql: str) -> list[list[str]]:
    """Run one statement as the bootstrap superuser inside the postgres container (local socket)."""
    out = compose(
        "exec", "-T", "postgres", "psql", "-X", "-A", "-t", "-F", "|", "-v", "ON_ERROR_STOP=1",
        "-U", "rf_admin", "-d", "relayforge", "-c", sql,
    ).stdout
    return [line.split("|") for line in out.splitlines() if line.strip()]


def http_get(path: str, base: str = BASE_URL) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(base + path, timeout=10) as r:  # noqa: S310 (fixed http base)
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def http_post_json(path: str, body: dict) -> tuple[int, bytes]:
    req = urllib.request.Request(  # noqa: S310
        BASE_URL + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def eventually(check: Callable[[], T | None], what: str, seconds: int = 90) -> T:
    """Poll until `check` returns a truthy value or the deadline passes. Fails with `what` on timeout."""
    deadline = time.monotonic() + seconds
    last: Exception | None = None
    while True:
        try:
            value = check()
            if value:
                return value
        except Exception as e:  # noqa: BLE001 (a probe may fail while the service is still registering)
            last = e
        if time.monotonic() >= deadline:
            raise AssertionError(f"timed out waiting for {what}" + (f": {last}" if last else ""))
        time.sleep(2)


def find_lists(node: object, key: str) -> list[list]:
    """Every list stored under a key that matches `key` case-insensitively, at any depth."""
    found: list[list] = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k.lower() == key and isinstance(v, list):
                found.append(v)
            found.extend(find_lists(v, key))
    elif isinstance(node, list):
        for v in node:
            found.extend(find_lists(v, key))
    return found
