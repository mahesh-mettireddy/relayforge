"""Aggregate release gate.

Each required stage job gets exactly one state:
  VERIFIED     job concluded success on this commit
  FAILED       job concluded failure, cancelled or timed out
  BLOCKED      credential-dependent stage with no credentials (ci-eval job blocked-no-credentials ran)
  NOT_STARTED  job skipped or missing. A skipped mandatory job is never success
  DEFERRED     listed in docs/evidence/stage_deferrals.csv with an owner approval reference

The release passes only when every required stage is VERIFIED, or DEFERRED with an approval reference.
BLOCKED, FAILED and NOT_STARTED each block the release. Exit code 1 otherwise.
"""
import csv
import json
import os
import pathlib
import sys
import urllib.request

REPO, SHA, TOKEN = os.environ["REPO"], os.environ["SHA"], os.environ["GH_TOKEN"]
REQUIRED = {
    "ci-fast": ["docs", "backend", "frontend", "gateway"],
    "ci-integration": ["integration"],
    "ci-security": ["secrets", "dependency-audit", "security-suite"],
    "ci-browser": ["e2e"],
    "ci-reliability": ["chaos"],
    "ci-eval": ["live-evals"],
    "spk-03-rls": ["rls"],
}


def api(path: str):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/{path}",
        headers={"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def deferrals() -> dict[str, str]:
    p = pathlib.Path("docs/evidence/stage_deferrals.csv")
    out: dict[str, str] = {}
    if p.exists():
        for row in csv.DictReader(p.read_text(encoding="utf-8").splitlines()):
            if row.get("approval", "").strip():
                out[f"{row['workflow']}/{row['job']}"] = row["approval"]
    return out


def classify(conclusion: str | None, blocked: bool) -> str:
    if conclusion == "success":
        return "VERIFIED"
    if blocked:
        return "BLOCKED"
    if conclusion in (None, "skipped", "missing"):
        return "NOT_STARTED"
    return "FAILED"


def main() -> int:
    runs = api(f"actions/runs?head_sha={SHA}&per_page=100")["workflow_runs"]
    defer = deferrals()
    table, ok = [], True
    for wf, jobs in REQUIRED.items():
        cands = sorted((r for r in runs if r["name"] == wf), key=lambda r: r["created_at"], reverse=True)
        got = {}
        if cands:
            got = {j["name"]: j["conclusion"] for j in api(f"actions/runs/{cands[0]['id']}/jobs?per_page=100")["jobs"]}
        for j in jobs:
            blocked = wf == "ci-eval" and j == "live-evals" and got.get("blocked-no-credentials") == "success"
            state = classify(got.get(j, "missing"), blocked)
            key = f"{wf}/{j}"
            if state != "VERIFIED" and key in defer:
                state = f"DEFERRED ({defer[key]})"
            elif state != "VERIFIED":
                ok = False
            table.append((key, state))
    lines = ["| Stage | State |", "|---|---|"] + [f"| {k} | {v} |" for k, v in table]
    out = "\n".join(lines)
    print(out)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(out + "\n")
    print("release gate:", "PASSED" if ok else "NOT PASSED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
