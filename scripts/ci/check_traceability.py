"""Traceability completeness and evidence checks.

Fails when: the file is missing, a row is VERIFIED without an evidence link, a row has no owning task,
no tier or no acceptance test, or an owning task does not exist in docs/TASKS.md.
"""
import pathlib
import re
import sys

p = pathlib.Path("docs/REQUIREMENTS_TRACEABILITY.md")
if not p.exists():
    print("docs/REQUIREMENTS_TRACEABILITY.md is missing")
    sys.exit(1)
tasks = set(re.findall(r"^\| (TASK-\d+) \|", pathlib.Path("docs/TASKS.md").read_text(encoding="utf-8"), re.M))
bad = []
for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
    if not line.startswith("| ") or line.startswith("| ID "):
        continue
    c = [x.strip() for x in line.strip().strip("|").split("|")]
    if len(c) < 8:
        continue
    rid, tier, tests, status, evidence, task = c[0], c[2], c[3], c[4], c[5], c[7]
    if status == "VERIFIED" and not re.search(r"https?://|^docs/evidence/", evidence):
        bad.append(f"{rid}: VERIFIED without evidence link")
    if tier.startswith("unassigned"):
        bad.append(f"{rid}: no tier")
    if tests.startswith("none declared"):
        bad.append(f"{rid}: no acceptance test")
    owners = [t.strip() for t in task.split(",")]
    if task == "unassigned" or any(t not in tasks for t in owners):
        bad.append(f"{rid}: owning task missing or unknown ({task})")
print("\n".join(bad[:60]) or "ok", f"\n{len(bad)} finding(s)")
sys.exit(1 if bad else 0)