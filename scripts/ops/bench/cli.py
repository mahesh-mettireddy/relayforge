"""Command line for the bench tools. Exit codes: 0 ok, 1 scenario failed or was skipped, 2 refused."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import scenarios as sc
from .common import BenchRefused, Result, TARGET_KINDS, check_limits, check_target, is_local_host, label_for

SCENARIOS = ("api-admission", "reads", "sse", "queue-pressure", "context-assembly", "pg-stats", "temporal-throughput", "cpu-mem")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Bounded load and resource sampling tools (TASK-48 preparation). Measures nothing by itself.")
    ap.add_argument("scenario", choices=SCENARIOS)
    ap.add_argument("--target", default="http://127.0.0.1:8000", help="base URL. Local only unless --allow-non-local-target")
    ap.add_argument("--target-kind", choices=TARGET_KINDS, required=True, help="stub results are labelled simulated, deployment results measured")
    ap.add_argument("--allow-non-local-target", action="store_true")
    ap.add_argument("--path", default="/health/ready")
    ap.add_argument("--requests", type=int, default=100)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--duration", type=float, default=10.0, help="seconds, upper bound for the whole scenario")
    ap.add_argument("--streams", type=int, default=5)
    ap.add_argument("--pid", type=int, action="append", default=[])
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--psql", default="psql")
    ap.add_argument("--pg-host", default="127.0.0.1")
    ap.add_argument("--pg-port", default="5432")
    ap.add_argument("--pg-user", default="rf_backup")
    ap.add_argument("--pg-db", default="relayforge")
    ap.add_argument("--pgpassfile")
    ap.add_argument("--temporal-bin", default="temporal")
    ap.add_argument("--temporal-address", default="127.0.0.1:7233")
    ap.add_argument("--temporal-namespace", default="default")
    ap.add_argument("--output", type=Path, help="write the JSON result here instead of stdout")
    return ap


def run(args: argparse.Namespace, runner=None) -> Result:
    from ops_common import SubprocessRunner

    runner = runner or SubprocessRunner()
    label_for(args.target_kind)
    base = check_target(args.target, args.allow_non_local_target)
    if args.scenario == "pg-stats" and not is_local_host(args.pg_host) and not args.allow_non_local_target:
        raise BenchRefused(f"database host {args.pg_host!r} is not local. Pass --allow-non-local-target only for a system you own.")
    if args.scenario == "temporal-throughput" and not is_local_host(args.temporal_address.rsplit(":", 1)[0]) and not args.allow_non_local_target:
        raise BenchRefused(f"temporal address {args.temporal_address!r} is not local. Pass --allow-non-local-target only for a system you own.")
    if args.scenario in ("pg-stats", "temporal-throughput", "cpu-mem"):
        check_limits(1, args.duration)
    else:
        check_limits(args.concurrency if args.scenario != "sse" else max(1, args.streams), args.duration, args.requests)
    k = args.target_kind
    if args.scenario == "api-admission":
        return sc.api_admission(base, k, args.path, args.requests, args.concurrency, args.duration)
    if args.scenario == "reads":
        return sc.reads(base, k, args.path, args.requests, args.concurrency, args.duration)
    if args.scenario == "context-assembly":
        return sc.context_assembly(base, k, args.path, args.requests, args.concurrency, args.duration)
    if args.scenario == "queue-pressure":
        return sc.queue_pressure(base, k, args.path, args.requests, args.concurrency, args.duration)
    if args.scenario == "sse":
        return sc.sse(base, k, args.path, args.streams, args.duration)
    if args.scenario == "pg-stats":
        return sc.pg_stats(base, k, runner, args.psql, args.pg_host, args.pg_port, args.pg_user, args.pg_db, args.pgpassfile)
    if args.scenario == "temporal-throughput":
        return sc.temporal_throughput(base, k, runner, args.temporal_bin, args.temporal_address, args.temporal_namespace, args.interval)
    if not args.pid:
        raise BenchRefused("cpu-mem needs at least one --pid")
    return sc.sample_cpu_mem(base, k, args.pid, args.duration, args.interval)


def main(argv=None, runner=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = run(args, runner)
    except BenchRefused as exc:
        sys.stderr.write(f"refused: {exc}\n")
        return 2
    text = json.dumps(result.to_dict(), indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0 if result.status == "OK" else 1
