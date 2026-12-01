"""Require every stage job to have succeeded on the release commit. Skipped is not success."""
import json
import os
import sys
import urllib.request

REPO, SHA, TOKEN = os.environ["REPO"], os.environ["SHA"], os.environ["GH_TOKEN"]
REQUIRED = {  # workflow name -> job names that must be 'success'
    "ci-fast": ["docs", "backend", "frontend", "gateway"],
    "ci-integration": ["integration"],
    "ci-security": ["secrets", "dependency-audit", "security-suite"],
    "ci-browser": ["e2e"],
    "ci-reliability": ["chaos"],
    "ci-eval": ["live-evals"],
}


def api(path: str):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/{path}",
        headers={"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


runs = api(f"actions/runs?head_sha={SHA}&per_page=100")["workflow_runs"]
problems = []
for wf, jobs in REQUIRED.items():
    candidates = sorted((r for r in runs if r["name"] == wf), key=lambda r: r["created_at"], reverse=True)
    if not candidates:
        problems.append(f"{wf}: no run for {SHA}")
        continue
    got = {j["name"]: j["conclusion"] for j in api(f"actions/runs/{candidates[0]['id']}/jobs?per_page=100")["jobs"]}
    for j in jobs:
        state = got.get(j, "missing")
        if state != "success":
            problems.append(f"{wf}/{j}: {state}")
for p in problems:
    print("NOT VERIFIED:", p)
print("release gate:", "FAILED" if problems else "all required stages succeeded")
sys.exit(1 if problems else 0)
