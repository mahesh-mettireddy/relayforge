"""Release gate CLI. Reads GitHub run results for the commit and applies scripts/ci/release_gate.py."""
import json
import os
import pathlib
import sys
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from release_gate import Policy, evaluate, parse_deferrals  # noqa: E402

REPO, SHA, TOKEN = os.environ["REPO"], os.environ["SHA"], os.environ["GH_TOKEN"]
VERSION = os.environ.get("RELEASE_VERSION", "")


def api(path: str):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/{path}",
        headers={"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def main() -> int:
    policy = Policy.load(pathlib.Path("docs/evidence/release_policy.json").read_text(encoding="utf-8"))
    dpath = pathlib.Path("docs/evidence/stage_deferrals.csv")
    deferrals = parse_deferrals(dpath.read_text(encoding="utf-8")) if dpath.exists() else []
    runs = api(f"actions/runs?head_sha={SHA}&per_page=100")["workflow_runs"]
    jobs: dict[str, dict[str, str | None]] = {}
    for wf in {k.split("/")[0] for k in policy.stages}:
        cands = sorted((r for r in runs if r["name"] == wf), key=lambda r: r["created_at"], reverse=True)
        if cands:
            jobs[wf] = {j["name"]: j["conclusion"] for j in api(f"actions/runs/{cands[0]['id']}/jobs?per_page=100")["jobs"]}
    ok, table = evaluate(jobs, policy, deferrals, VERSION)
    out = "\n".join(["| Stage | State |", "|---|---|"] + [f"| {k} | {v} |" for k, v in table])
    print(out)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(out + "\n")
    print("release gate:", "PASSED" if ok else "NOT PASSED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
