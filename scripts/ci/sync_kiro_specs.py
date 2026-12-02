"""Validate docs/TASKS.md and generate .kiro/specs/*/tasks.md from it (RF-A03). `--check` fails on drift.

Checks: duplicate task IDs, dangling dependencies, dependency cycles, tasks with no tier, and the gate rules
of RF-A10 (TASK-06 never depends on TASK-51, TASK-51 lists explicit prerequisites and never depends on TASK-52
or on itself). The three spec task lists are generated, so they cannot contradict the master graph.
"""
import pathlib
import re
import sys

TASKS = pathlib.Path("docs/TASKS.md")
SPECS = {"L1": "l1-shadow-workflow", "L2": "l2-governed-write", "L3": "l3-breadth-release"}
TITLES = {
    "L1": "L1 Shadow workflow",
    "L2": "L2 Governed write",
    "L3": "L3 Breadth and release",
}


def expand(dep: str) -> list[str]:
    out: list[str] = []
    for part in [p.strip() for p in re.split(r",", dep) if p.strip()]:
        part = part.split(" ")[0].rstrip(".")
        if part.lower() in ("none", "all", "-"):
            if part.lower() == "all":
                out.append("ALL")
            continue
        m = re.fullmatch(r"TASK-(\d+)\.\.(?:TASK-)?(\d+)", part)
        if m:
            out += [f"TASK-{i:02d}" for i in range(int(m.group(1)), int(m.group(2)) + 1)]
        elif re.fullmatch(r"TASK-\d+", part):
            out.append(part)
    return out


def parse() -> dict[str, dict[str, object]]:
    tasks: dict[str, dict[str, object]] = {}
    problems: list[str] = []
    for line in TASKS.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\| (TASK-\d+) \| (.*) \|$", line)
        if not m:
            continue
        cells = [c.strip() for c in m.group(2).split(" | ")]
        if len(cells) < 5:
            problems.append(f"{m.group(1)}: malformed row")
            continue
        tid = m.group(1)
        if tid in tasks:
            problems.append(f"{tid}: duplicate id")
        title, tier, deps, exit_test, status = cells[0], cells[1], cells[2], cells[3], " | ".join(cells[4:])
        if tier not in SPECS:
            problems.append(f"{tid}: tier missing or invalid ({tier})")
        tasks[tid] = {"title": title, "tier": tier, "deps": expand(deps), "exit": exit_test, "status": status}
    if problems:
        raise SystemExit("\n".join(problems))
    return tasks


def validate(tasks: dict[str, dict[str, object]]) -> list[str]:
    bad: list[str] = []
    for tid, t in tasks.items():
        for d in t["deps"]:  # type: ignore[union-attr]
            if d == "ALL":
                bad.append(f"{tid}: ambiguous dependency 'all'")
            elif d not in tasks:
                bad.append(f"{tid}: dangling dependency {d}")
            elif d == tid:
                bad.append(f"{tid}: depends on itself")
    # cycles (depth-first search)
    state: dict[str, int] = {}

    def visit(n: str, path: list[str]) -> None:
        if state.get(n) == 2:
            return
        if state.get(n) == 1:
            bad.append("cycle: " + " -> ".join(path[path.index(n):] + [n]))
            return
        state[n] = 1
        for d in tasks[n]["deps"]:  # type: ignore[union-attr]
            if d in tasks:
                visit(d, path + [n])
        state[n] = 2

    for n in tasks:
        visit(n, [])
    deps = {k: set(v["deps"]) for k, v in tasks.items()}  # type: ignore[arg-type]
    if "TASK-06" in deps and "TASK-51" in deps["TASK-06"]:
        bad.append("TASK-06 must not depend on the release gate TASK-51")
    if "TASK-51" in deps:
        if "TASK-52" in deps["TASK-51"]:
            bad.append("TASK-51 must not depend on the demo task TASK-52")
        if len(deps["TASK-51"]) < 10:
            bad.append("TASK-51 must enumerate its prerequisites")
    return bad


def render(tier: str, tasks: dict[str, dict[str, object]]) -> str:
    out = [
        f"# Tasks: {TITLES[tier]}",
        "",
        "Generated from `docs/TASKS.md` by `scripts/ci/sync_kiro_specs.py`. Do not edit by hand.",
        "A box is checked only for a VERIFIED task (the status text starts with VERIFIED).",
        "Heavy verification runs in GitHub Actions (ADR-23). Do not run the Docker stack locally.",
        "",
    ]
    for tid, t in tasks.items():
        if t["tier"] != tier:
            continue
        done = str(t["status"]).startswith("VERIFIED")
        deps = ", ".join(t["deps"]) or "none"  # type: ignore[arg-type]
        out.append(f"- [{'x' if done else ' '}] {tid} {t['title']}")
        out.append(f"  - Depends: {deps}. Exit: {t['exit']}. Status: {str(t['status'])[:110]}")
    return "\n".join(out) + "\n"


def main() -> int:
    tasks = parse()
    bad = validate(tasks)
    if bad:
        print("\n".join(bad))
        return 1
    drift = []
    for tier, spec in SPECS.items():
        path = pathlib.Path(".kiro/specs") / spec / "tasks.md"
        text = render(tier, tasks)
        if "--check" in sys.argv:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                drift.append(str(path))
        else:
            path.write_text(text, encoding="utf-8", newline="\n")
    if drift:
        print("out of date: " + ", ".join(drift) + ". Run scripts/ci/sync_kiro_specs.py")
        return 1
    print(f"{len(tasks)} tasks valid, specs {'in sync' if '--check' in sys.argv else 'written'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
