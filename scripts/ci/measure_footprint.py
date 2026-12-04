#!/usr/bin/env python3
"""SPK-08: measure the Compose stack footprint on the current host.

Brings the stack up, samples `docker stats --no-stream` per container over a fixed window, and
records host nproc/memory, image sizes, time to healthy, restart counts and OOM flags. Writes a JSON
artifact and a markdown table. Every number comes from a command run on this host.

Refusal rule: numbers are recorded only from a valid run. Every required service must be running, and
healthy where it defines a healthcheck, with a restart count of zero, both before and after sampling.
Otherwise the script writes a refusal artifact (status "refused", the problems, and container states,
with no memory or CPU figures), prints the reasons, and exits 1. A valid run is labelled synthetic: an
idle stack on a shared runner with no real traffic, not a production sizing.

The caller may sample a running stack while a separate authenticated browser drives real Shadow traffic.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

_UNITS = {
    "b": 1, "kb": 1000, "mb": 1000**2, "gb": 1000**3, "tb": 1000**4,
    "kib": 1024, "mib": 1024**2, "gib": 1024**3, "tib": 1024**4,
}
_SIZE = re.compile(r"^\s*([0-9]*\.?[0-9]+)\s*([a-zA-Z]+)\s*$")


def parse_size(text):
    """Parse a docker size string such as '12.5MiB' into bytes. Raises ValueError on bad input."""
    m = _SIZE.match(text or "")
    if not m or m.group(2).lower() not in _UNITS:
        raise ValueError(f"unparseable size: {text!r}")
    return int(round(float(m.group(1)) * _UNITS[m.group(2).lower()]))


def parse_percent(text):
    t = (text or "").strip()
    if not t.endswith("%"):
        raise ValueError(f"unparseable percent: {text!r}")
    return float(t[:-1])


def parse_stats_line(line):
    """Parse one `docker stats --no-stream --format '{{json .}}'` line into a sample dict."""
    row = json.loads(line)
    used, _, limit = row["MemUsage"].partition("/")
    return {
        "name": row["Name"],
        "cpu_percent": parse_percent(row["CPUPerc"]),
        "mem_bytes": parse_size(used),
        "mem_limit_bytes": parse_size(limit),
        "pids": int(row["PIDs"]),
    }


def parse_stats(output):
    return [parse_stats_line(ln) for ln in output.splitlines() if ln.strip()]


def aggregate(samples_by_name):
    """Reduce per-container sample lists to peak and mean figures."""
    out = {}
    for name, samples in samples_by_name.items():
        mem = [s["mem_bytes"] for s in samples]
        cpu = [s["cpu_percent"] for s in samples]
        out[name] = {
            "samples": len(samples),
            "mem_peak_bytes": max(mem),
            "mem_mean_bytes": int(sum(mem) / len(mem)),
            "cpu_peak_percent": max(cpu),
            "cpu_mean_percent": round(sum(cpu) / len(cpu), 3),
            "pids_peak": max(s["pids"] for s in samples),
        }
    return out


def evaluate(containers):
    """Return a list of failure strings. `containers` maps name to a merged record."""
    problems = []
    for name, c in sorted(containers.items()):
        if c.get("restart_count", 0) > 0:
            problems.append(f"{name}: restarted {c['restart_count']} time(s)")
        if c.get("oom_killed"):
            problems.append(f"{name}: OOM killed")
        if c.get("status") != "running":
            problems.append(f"{name}: status is {c.get('status')!r}, expected running")
        limit = c.get("mem_limit_bytes") or 0
        if limit and c.get("mem_peak_bytes", 0) > limit:
            problems.append(f"{name}: peak {c['mem_peak_bytes']} B exceeds limit {limit} B")
    return problems


LABEL = "synthetic: idle stack on a hosted runner, no real traffic; not a production sizing"


def check_ready(containers, required):
    """Return reasons to refuse measurement. `containers` maps name to an inspect record.

    Each required service must have at least one container, which must be running (a one-shot service
    that exited 0 without restarts is accepted), healthy when it defines a healthcheck, and never restarted.
    """
    problems = []
    by_service = {}
    for name, c in containers.items():
        by_service.setdefault(c.get("service") or name, []).append((name, c))
    for svc in sorted(required):
        if svc not in by_service:
            problems.append(f"{svc}: required service has no container")
            continue
        for name, c in by_service[svc]:
            if c.get("restart_count", 0) > 0:
                problems.append(f"{svc}: restarted {c['restart_count']} time(s), refusing to record numbers")
            oneshot_done = c.get("status") == "exited" and c.get("exit_code") == 0
            if c.get("status") != "running" and not oneshot_done:
                problems.append(f"{svc}: status is {c.get('status')!r}, not running")
            health = c.get("health")
            if health is not None and health != "healthy" and not oneshot_done:
                problems.append(f"{svc}: health is {health!r}, not healthy")
    return problems


def run(cmd, check=True):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if check and r.returncode != 0:
        sys.stderr.write(f"$ {' '.join(cmd)}\n{r.stdout}\n{r.stderr}\n")
        raise SystemExit(f"command failed ({r.returncode}): {' '.join(cmd)}")
    return r


def host_facts():
    mem_kib = None
    with open("/proc/meminfo", encoding="utf-8") as fh:
        for ln in fh:
            if ln.startswith("MemTotal:"):
                mem_kib = int(ln.split()[1])
    info = json.loads(run(["docker", "info", "--format", "{{json .}}"]).stdout)
    return {
        "nproc": os.cpu_count(),
        "mem_total_bytes": mem_kib * 1024 if mem_kib is not None else None,
        "docker_server_version": info.get("ServerVersion"),
        "docker_ncpu": info.get("NCPU"),
        "docker_mem_total_bytes": info.get("MemTotal"),
        "compose_version": run(["docker", "compose", "version", "--short"]).stdout.strip(),
        "runner_image": os.environ.get("ImageVersion"),
    }


def available_memory_bytes():
    with open("/proc/meminfo", encoding="utf-8") as fh:
        return next(int(line.split()[1]) * 1024 for line in fh if line.startswith("MemAvailable:"))


def compose_ids(running_only=False):
    cmd = ["docker", "compose", "ps", "-q"] if running_only else ["docker", "compose", "ps", "-a", "-q"]
    return run(cmd).stdout.split()


def inspect(ids):
    data = json.loads(run(["docker", "inspect", *ids]).stdout)
    res = {}
    for d in data:
        name = d["Name"].lstrip("/")
        img = json.loads(run(["docker", "image", "inspect", d["Image"]]).stdout)[0]
        res[name] = {
            "id": d["Id"],
            "service": d["Config"]["Labels"].get("com.docker.compose.service"),
            "image": d["Config"]["Image"],
            "image_size_bytes": img["Size"],
            "status": d["State"]["Status"],
            "health": (d["State"].get("Health") or {}).get("Status"),
            "exit_code": d["State"]["ExitCode"],
            "oom_killed": d["State"]["OOMKilled"],
            "restart_count": d["RestartCount"],
            "mem_limit_config_bytes": d["HostConfig"]["Memory"] or None,
        }
    return res


def candidate_sha():
    sha = os.environ.get("GITHUB_SHA")
    if sha:
        return sha
    r = run(["git", "rev-parse", "HEAD"], check=False)
    return r.stdout.strip() or None


def parse_connections(output):
    """`usename|count` lines from pg_stat_activity into {role: connections}. Blank lines are ignored."""
    counts = {}
    for line in output.splitlines():
        if "|" in line:
            role, _, n = line.partition("|")
            counts[role.strip()] = int(n)
    return counts


def database_connections():
    """PostgreSQL connections per role of the application database, from the postgres container itself. The
    admin password is read inside the container and never leaves it. Returns None when it cannot be measured."""
    script = (
        'PGPASSWORD="$(cat /run/secrets/pg_admin)" psql -X -h 127.0.0.1 -U rf_admin -d relayforge -Atq -c '
        '"SELECT usename, count(*) FROM pg_stat_activity WHERE datname = current_database() GROUP BY 1 ORDER BY 1"'
    )
    r = run(["docker", "compose", "exec", "-T", "postgres", "sh", "-c", script], check=False)
    if r.returncode != 0:
        return None
    try:
        return parse_connections(r.stdout)
    except ValueError:
        return None


def shadow_run_latency(path):
    """The demo shadow run's admission-to-terminal latency recorded by scripts/demo/wait_shadow_run.py, or None."""
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and doc.get("latency_seconds") is not None else None


def compose_services():
    return run(["docker", "compose", "config", "--services"]).stdout.split()


def write_outputs(result, out, summary, md):
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2, sort_keys=True)
    print(md)
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(md)


def refusal(meta, problems, containers):
    """Artifact for a refused run. States only: no memory or CPU figures are recorded."""
    states = {
        n: {k: c.get(k) for k in ("service", "image", "status", "health", "exit_code", "oom_killed", "restart_count")}
        for n, c in containers.items()
    }
    result = dict(meta, status="refused", problems=problems, container_states=states)
    md = "## SPK-08 stack footprint: REFUSED (no numbers recorded)\n\n" + "\n".join(f"- {p}" for p in problems) + "\n"
    return result, md


def fmt_mib(b):
    return "n/a" if b is None else f"{b / 1024**2:.1f}"


def table(result):
    rows = [
        "| Service | Image MiB | Mem mean MiB | Mem peak MiB | Limit MiB | CPU mean % | CPU peak % | Restarts | OOM | Status |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for name, c in sorted(result["containers"].items()):
        rows.append(
            f"| {c.get('service') or name} | {fmt_mib(c['image_size_bytes'])} | {fmt_mib(c.get('mem_mean_bytes'))} "
            f"| {fmt_mib(c.get('mem_peak_bytes'))} | {fmt_mib(c.get('mem_limit_bytes'))} "
            f"| {c.get('cpu_mean_percent', 'n/a')} | {c.get('cpu_peak_percent', 'n/a')} "
            f"| {c['restart_count']} | {c['oom_killed']} | {c['status']} |"
        )
    h = result["host"]
    head = [
        "## SPK-08 stack footprint",
        "",
        f"Label: {result['label']}. Candidate SHA: {result['candidate_sha']}.",
        f"Host: nproc {h['nproc']}, memory {fmt_mib(h['mem_total_bytes'])} MiB, Docker {h['docker_server_version']}, "
        f"Compose {h['compose_version']}. Runner image: {h['runner_image']}.",
        f"Image build: {result['build_seconds']:.1f} s. Start to healthy: {result['startup_seconds']:.1f} s. "
        f"Sampling: {result['window_seconds']} s window, {result['interval_seconds']} s interval. Load: {result['load']}.",
        f"Minimum available host memory: {fmt_mib(result['min_host_available_bytes'])} MiB. "
        f"Minimum free checkout disk: {fmt_mib(result['min_checkout_free_bytes'])} MiB. "
        f"Running service memory limits: {fmt_mib(result['running_mem_limit_bytes'])} MiB.",
        "",
    ]
    conns = result.get("database_connections")
    run_latency = result.get("shadow_run")
    head += [
        "Database connections by role (pg_stat_activity, after sampling): "
        + (", ".join(f"{r} {n}" for r, n in sorted(conns.items())) if conns else "not measured"),
        "Demo shadow run, admission to terminal state (server timestamps): "
        + (f"{run_latency['latency_seconds']} s ({run_latency.get('status')})" if run_latency else "not measured"),
        "",
    ]
    tail = ["", "Result: " + ("FAIL" if result["problems"] else "PASS")] + [f"- {p}" for p in result["problems"]]
    return "\n".join(head + rows + tail) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--window", type=int, default=120, help="sampling window in seconds")
    ap.add_argument("--interval", type=int, default=10, help="seconds between samples")
    ap.add_argument("--settle", type=int, default=30, help="seconds to wait after healthy before sampling")
    ap.add_argument("--wait-timeout", type=int, default=600)
    ap.add_argument("--require", action="append", help="required service (repeatable); default: every compose service")
    ap.add_argument("--out", default="footprint.json")
    ap.add_argument("--summary", default=os.environ.get("GITHUB_STEP_SUMMARY"))
    ap.add_argument("--existing", action="store_true", help="sample an already running Compose stack without rebuilding")
    ap.add_argument("--shadow-run", default=".demo/shadow-run.json",
                    help="JSON written by scripts/demo/wait_shadow_run.py --result, read when present")
    ap.add_argument("--load", choices=("idle", "browser-shadow"), default="idle")
    args = ap.parse_args()
    if args.load != "idle" and not args.existing:
        ap.error("measuring browser traffic requires --existing")

    host = host_facts()
    meta = {
        "label": LABEL if args.load == "idle" else "synthetic browser acceptance on the measured host",
        "candidate_sha": candidate_sha(),
        "host": host,
        "window_seconds": args.window,
        "interval_seconds": args.interval,
        "settle_seconds": args.settle,
        "load": "none (idle only)" if args.load == "idle" else "authenticated Shadow browser journey",
    }
    problems = []
    build_s = startup_s = 0.0
    if not args.existing:
        t0 = time.monotonic()
        run(["docker", "compose", "build"])
        build_s = time.monotonic() - t0
        t1 = time.monotonic()
        up = run(["docker", "compose", "up", "-d", "--wait", "--wait-timeout", str(args.wait_timeout)], check=False)
        startup_s = time.monotonic() - t1
        if up.returncode != 0:
            problems.append(f"compose up --wait failed ({up.returncode}): {up.stderr.strip()[-500:]}")
    required = args.require or compose_services()

    ids = compose_ids()
    pre = inspect(ids) if ids else {}
    problems += check_ready(pre, required)
    if problems:
        result, md = refusal(meta, problems, pre)
        write_outputs(result, args.out, args.summary, md)
        return 1

    running = compose_ids(running_only=True)  # docker stats on exited one-shot containers has no usable figures
    time.sleep(args.settle)
    samples = {}
    min_available_memory = available_memory_bytes()
    min_free_disk = shutil.disk_usage(".").free
    deadline = time.monotonic() + args.window
    while running:
        r = run(["docker", "stats", "--no-stream", "--format", "{{json .}}", *running])
        min_available_memory = min(min_available_memory, available_memory_bytes())
        min_free_disk = min(min_free_disk, shutil.disk_usage(".").free)
        for s in parse_stats(r.stdout):
            samples.setdefault(s["name"], []).append(s)
        if time.monotonic() + args.interval > deadline:
            break
        time.sleep(args.interval)

    db_connections = database_connections()  # after the window: connections held once the work is done
    info = inspect(ids)
    problems += check_ready(info, required)  # a restart or unhealthy state during the window voids the samples
    if problems:
        result, md = refusal(meta, problems, info)
        write_outputs(result, args.out, args.summary, md)
        return 1
    agg = aggregate(samples)
    containers = {}
    for name, rec in info.items():
        merged = dict(rec)
        merged.update(agg.get(name, {}))
        limits = [s["mem_limit_bytes"] for s in samples.get(name, [])]
        merged["mem_limit_bytes"] = rec["mem_limit_config_bytes"] or (limits[0] if limits else None)
        containers[name] = merged
    # one-shot services (for example migrate) that exited 0 are not running by design and have no samples
    for name, c in list(containers.items()):
        if c["status"] == "exited" and c["exit_code"] == 0 and not c["restart_count"]:
            c["status"] = "running"  # normalised below for evaluation only
            c["completed_oneshot"] = True
    problems += evaluate(containers)
    for c in containers.values():
        if c.pop("completed_oneshot", False):
            c["status"] = "exited(0)"
    if problems:
        result, md = refusal(meta, problems, containers)
        write_outputs(result, args.out, args.summary, md)
        return 1
    result = dict(
        meta,
        status="measured",
        build_seconds=build_s,
        startup_seconds=startup_s,
        required_services=sorted(required),
        containers=containers,
        sample_counts={n: c.get("samples", 0) for n, c in containers.items()},
        sum_mem_peak_bytes=sum(c.get("mem_peak_bytes", 0) for c in containers.values()),
        sum_mem_limit_bytes=sum(c.get("mem_limit_bytes") or 0 for c in containers.values()),
        running_mem_limit_bytes=sum(c.get("mem_limit_bytes") or 0 for c in containers.values() if c["status"] == "running"),
        database_connections=db_connections,
        shadow_run=shadow_run_latency(args.shadow_run),
        min_host_available_bytes=min_available_memory,
        min_checkout_free_bytes=min_free_disk,
        problems=[],
    )
    write_outputs(result, args.out, args.summary, table(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
