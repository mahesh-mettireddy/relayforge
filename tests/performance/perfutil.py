"""Measurement helpers of the T24 suite: percentiles, the report document and its NFR-09 fields. Test code only.

Rules (TEST_STRATEGY section 9, SRD 2.1, NFR-09, NFR-13): values are measured outputs of the run, never copied
from targets; no percentile is reported from fewer than 20 samples; a target comparison reads "met", "missed" or
"not measured"; anything not measured is "unknown"; skipped parts are listed as skipped.
"""
import math
import os
import platform
from pathlib import Path
from typing import Any

import psycopg

MIN_PERCENTILE_SAMPLES = 20  # SRD 2.1 placeholder rule


def percentile(values: list[float], p: float) -> float:
    """Nearest-rank percentile."""
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


def summarize(samples_ms: list[float]) -> dict[str, Any]:
    out: dict[str, Any] = {"samples": len(samples_ms)}
    if not samples_ms:
        return out | {"p50_ms": "unknown", "p95_ms": "unknown", "max_ms": "unknown"}
    out["max_ms"] = round(max(samples_ms), 2)
    if len(samples_ms) < MIN_PERCENTILE_SAMPLES:
        return out | {"p50_ms": "too few samples", "p95_ms": "too few samples"}
    return out | {"p50_ms": round(percentile(samples_ms, 50), 2), "p95_ms": round(percentile(samples_ms, 95), 2)}


def versus(value: Any, target: float, *, lower_is_better: bool = True) -> str:
    if not isinstance(value, int | float):
        return "not measured"
    ok = value <= target if lower_is_better else value >= target
    return "met" if ok else "missed"


def hardware() -> dict[str, Any]:
    model = "unknown"
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("model name"):
                model = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    mem = "unknown"
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                mem = f"{int(line.split()[1]) // 1024} MiB"
    except OSError:
        pass
    return {"cpu_model": model, "cpu_count": os.cpu_count(), "memory_total": mem, "os": platform.platform(),
            "runner": os.environ.get("RUNNER_NAME") or os.environ.get("HOSTNAME") or "local",
            "container_limits": "none (processes on the host)"}


def db_sizes(dsn: str) -> dict[str, int]:
    with psycopg.connect(dsn) as c:
        return {t: int(c.execute(f"SELECT count(*) FROM {t}").fetchone()[0])  # type: ignore[index]  # noqa: S608
                for t in ("tenants", "runs", "run_events", "outbox", "commands", "audit_events")}


class Report:
    def __init__(self) -> None:
        self.software: dict[str, Any] = {}
        self.configuration: dict[str, Any] = {}
        self.resources: dict[str, Any] = {}
        self.scenarios: dict[str, Any] = {}
        self.skipped: dict[str, str] = {
            "model_dependent_latency": "SKIPPED: no model call in this suite; the planner is the scripted double",
            "provider_throttling": "SKIPPED: no provider in this suite",
            "frontend_metrics": "not measured here (T27)",
        }

    def add(self, name: str, result: dict[str, Any]) -> None:
        self.scenarios[name] = result

    def document(self) -> dict[str, Any]:
        return {"suite": "T24", "label": "measured", "hardware": hardware(), "software": self.software,
                "configuration": self.configuration, "resources": self.resources, "scenarios": self.scenarios,
                "skipped": self.skipped,
                "note": "Measurements of this run on this host only. Not a benchmark and not a capacity claim."}
