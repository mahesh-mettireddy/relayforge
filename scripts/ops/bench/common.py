"""Shared pieces of the bench tools: target guard, bounded concurrency, statistics, result labelling.

Stdlib only. Nothing here talks to anything except the target URL given by the operator.
"""
from __future__ import annotations

import ipaddress
import platform
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Optional
from urllib.parse import urlsplit

MAX_CONCURRENCY = 64
MAX_DURATION_S = 300
MAX_REQUESTS = 100_000
# A stub server only checks the tool. Its numbers describe the stub and the tool, never the product.
LABEL_SIMULATED = "simulated"
LABEL_MEASURED = "measured"
TARGET_KINDS = ("stub", "deployment")


class BenchRefused(Exception):
    """The tool refuses to run. The CLI maps this to exit code 2 and nothing was sent."""


def is_local_host(host: str) -> bool:
    """True for localhost and loopback literals. Names are not resolved, so a DNS name never counts as local."""
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def check_target(url: str, allow_non_local: bool) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BenchRefused(f"target must be an http or https URL with a host: {url!r}")
    if parts.username or parts.password:
        raise BenchRefused("credentials in the target URL are refused")
    if not is_local_host(parts.hostname) and not allow_non_local:
        raise BenchRefused(
            f"target host {parts.hostname!r} is not local. Pass --allow-non-local-target only for a system you own "
            "and are allowed to load."
        )
    return url.rstrip("/")


def check_limits(concurrency: int, duration_s: float, requests: Optional[int] = None) -> None:
    if not 1 <= concurrency <= MAX_CONCURRENCY:
        raise BenchRefused(f"--concurrency must be between 1 and {MAX_CONCURRENCY}")
    if not 0 < duration_s <= MAX_DURATION_S:
        raise BenchRefused(f"--duration must be above 0 and at most {MAX_DURATION_S} seconds")
    if requests is not None and not 1 <= requests <= MAX_REQUESTS:
        raise BenchRefused(f"--requests must be between 1 and {MAX_REQUESTS}")


def label_for(target_kind: str) -> str:
    if target_kind not in TARGET_KINDS:
        raise BenchRefused(f"--target-kind must be one of {TARGET_KINDS}")
    return LABEL_MEASURED if target_kind == "deployment" else LABEL_SIMULATED


def percentile(sorted_values: list[float], q: float) -> Optional[float]:
    if not sorted_values:
        return None
    idx = min(len(sorted_values) - 1, max(0, int(round(q * (len(sorted_values) - 1)))))
    return sorted_values[idx]


def summarize_latencies(ms: list[float]) -> dict:
    s = sorted(ms)
    return {
        "count": len(s),
        "min_ms": s[0] if s else None,
        "p50_ms": percentile(s, 0.50),
        "p95_ms": percentile(s, 0.95),
        "max_ms": s[-1] if s else None,
    }


def run_bounded(task: Callable[[int], dict], total: int, concurrency: int, deadline: Optional[float] = None) -> list[dict]:
    """Runs task(i) for i in range(total) with at most `concurrency` in flight. Stops starting new work at `deadline`
    (a time.monotonic value). Exceptions inside a task become an error record and never propagate."""

    def guarded(i: int) -> dict:
        if deadline is not None and time.monotonic() >= deadline:
            return {"skipped": True}
        try:
            return task(i)
        except Exception as exc:  # noqa: BLE001 - the record keeps the exception class only
            return {"error": type(exc).__name__}

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        return [r for r in pool.map(guarded, range(total)) if not r.get("skipped")]


@dataclass
class Result:
    scenario: str
    target: str
    target_kind: str
    status: str  # OK, SKIPPED_NO_TOOL, REFUSED
    data: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "scenario": self.scenario,
            "label": label_for(self.target_kind),
            "status": self.status,
            "target": self.target,
            "target_kind": self.target_kind,
            "host": {"platform": platform.platform(), "python": platform.python_version(), "nodename": socket.gethostname()},
            "finished_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "data": self.data,
            "notes": self.notes
            + [
                "This result describes this target on this host at this time only.",
                "No capacity, availability or recovery claim may be derived from a simulated result.",
            ],
        }
