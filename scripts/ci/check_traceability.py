"""Traceability completeness and evidence checks.

Fails when: the file is missing, a row is VERIFIED without an evidence link, a row has no owning task,
no tier or no acceptance test, or an owning task does not exist in docs/TASKS.md.
"""
import pathlib
import re
import subprocess
import sys

p = pathlib.Path("docs/REQUIREMENTS_TRACEABILITY.md")
if not p.exists():
    print("docs/REQUIREMENTS_TRACEABILITY.md is missing")
    sys.exit(1)
def _is_git() -> bool:
    return subprocess.run(["git", "rev-parse", "--git-dir"], capture_output=True).returncode == 0


tasks = set(re.findall(r"^\| (TASK-\d+) \|", pathlib.Path("docs/TASKS.md").read_text(encoding="utf-8"), re.M))
bad = []
seen_ids: set[str] = set()
for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
    if not line.startswith("| ") or line.startswith("| ID "):
        continue
    c = [x.strip() for x in line.strip().strip("|").split("|")]
    if len(c) < 9:
        bad.append(f"malformed row: {c[0] if c else '?'}")
        continue
    rid, tier, tests, status, evidence, task = c[0], c[2], c[3], c[4], c[5], c[7]
    if rid in seen_ids:
        bad.append(f"{rid}: duplicate id")
    seen_ids.add(rid)
    if status not in {"NOT_STARTED", "IN_PROGRESS", "VERIFIED", "FAILED", "BLOCKED", "DEFERRED"}:
        bad.append(f"{rid}: invalid status {status}")
    for tt in re.findall(r"T\d+", tests):
        if not re.fullmatch(r"T(0[1-9]|1\d|2[0-8])", tt):
            bad.append(f"{rid}: invalid test reference {tt}")
    if status == "VERIFIED":
        parts = (evidence.split("|") + ["", "", "", ""])[:4]
        run, commit, job, ev_tests = parts
        if not re.fullmatch(r"https://github\.com/[^/]+/[^/]+/actions/runs/\d+", run):
            bad.append(f"{rid}: VERIFIED needs a workflow run URL")
        if not re.fullmatch(r"[0-9a-f]{40}", commit):
            bad.append(f"{rid}: VERIFIED needs the 40-character commit SHA")
        if not job:
            bad.append(f"{rid}: VERIFIED needs the job name")
        declared = set(re.findall(r"T\d\d", tests))
        claimed = set(re.findall(r"T\d\d", ev_tests))
        if not claimed or not claimed <= declared:
            bad.append(f"{rid}: VERIFIED evidence must name tests from the requirement ({sorted(declared)})")
        if commit and re.fullmatch(r"[0-9a-f]{40}", commit) and _is_git():
            if subprocess.run(["git", "merge-base", "--is-ancestor", commit, "HEAD"], capture_output=True).returncode != 0:
                bad.append(f"{rid}: evidence commit is not in the history of HEAD (stale or unknown)")
    if tier.startswith("unassigned"):
        bad.append(f"{rid}: no tier")
    if tests.startswith("none declared"):
        bad.append(f"{rid}: no acceptance test")
    owners = [t.strip() for t in task.split(",")]
    if task == "unassigned" or any(t not in tasks for t in owners):
        bad.append(f"{rid}: owning task missing or unknown ({task})")
print("\n".join(bad[:60]) or "ok", f"\n{len(bad)} finding(s)")
sys.exit(1 if bad else 0)