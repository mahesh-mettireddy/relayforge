#!/usr/bin/env python3
"""SPK-08: measure the Compose stack footprint on the current host (idle only).

Brings the stack up, samples `docker stats --no-stream` per container over a fixed window, and
records host nproc/memory, image sizes, time to healthy, restart counts and OOM flags. Writes a JSON
artifact and a markdown table. Exits 1 if any container restarted, was OOM killed, is not running, or
peaked above its configured memory limit. Every number comes from a command run on this host.

No synthetic load is applied: the application entry points are not yet serving a real endpoint that
this script can drive without inventing traffic, so only the idle profile is measured.
"""
import argparse
import json
import os
import re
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
            "exit_code": d["State"]["ExitCode"],
            "oom_killed": d["State"]["OOMKilled"],
            "restart_count": d["RestartCount"],
            "mem_limit_config_bytes": d["HostConfig"]["Memory"] or None,
        }
    return res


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
        "## SPK-08 stack footprint (idle)",
        "",
        f"Host: nproc {h['nproc']}, memory {fmt_mib(h['mem_total_bytes'])} MiB, Docker {h['docker_server_version']}, "
        f"Compose {h['compose_version']}. Runner image: {h['runner_image']}.",
        f"Image build: {result['build_seconds']:.1f} s. Start to healthy: {result['startup_seconds']:.1f} s. "
        f"Sampling: {result['window_seconds']} s window, {result['interval_seconds']} s interval. Load: none (idle only).",
        "",
    ]
    tail = ["", "Result: " + ("FAIL" if result["problems"] else "PASS")] + [f"- {p}" for p in result["problems"]]
    return "\n".join(head + rows + tail) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--window", type=int, default=120, help="idle sampling window in seconds")
    ap.add_argument("--interval", type=int, default=10, help="seconds between samples")
    ap.add_argument("--settle", type=int, default=30, help="seconds to wait after healthy before sampling")
    ap.add_argument("--wait-timeout", type=int, default=600)
    ap.add_argument("--out", default="footprint.json")
    ap.add_argument("--summary", default=os.environ.get("GITHUB_STEP_SUMMARY"))
    args = ap.parse_args()

    host = host_facts()
    t0 = time.monotonic()
    run(["docker", "compose", "build"])
    build_s = time.monotonic() - t0
    t1 = time.monotonic()
    up = run(["docker", "compose", "up", "-d", "--wait", "--wait-timeout", str(args.wait_timeout)], check=False)
    startup_s = time.monotonic() - t1
    problems = []
    if up.returncode != 0:
        problems.append(f"compose up --wait failed ({up.returncode}): {up.stderr.strip()[-500:]}")

    ids = compose_ids()
    running = compose_ids(running_only=True)  # docker stats on exited one-shot containers has no usable figures
    time.sleep(args.settle)
    samples = {}
    deadline = time.monotonic() + args.window
    while running:
        r = run(["docker", "stats", "--no-stream", "--format", "{{json .}}", *running])
        for s in parse_stats(r.stdout):
            samples.setdefault(s["name"], []).append(s)
        if time.monotonic() + args.interval > deadline:
            break
        time.sleep(args.interval)

    info = inspect(ids) if ids else {}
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
    result = {
        "host": host,
        "build_seconds": build_s,
        "startup_seconds": startup_s,
        "window_seconds": args.window,
        "interval_seconds": args.interval,
        "settle_seconds": args.settle,
        "load": "none (idle only)",
        "containers": containers,
        "sum_mem_peak_bytes": sum(c.get("mem_peak_bytes", 0) for c in containers.values()),
        "sum_mem_limit_bytes": sum(c.get("mem_limit_bytes") or 0 for c in containers.values()),
        "problems": problems,
    }
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2, sort_keys=True)
    md = table(result)
    print(md)
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as fh:
            fh.write(md)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
