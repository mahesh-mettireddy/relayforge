"""Release gate CLI. Reads GitHub run results and evidence for the candidate head SHA and applies release_gate.py.

Environment: REPO (owner/name), SHA (full candidate head SHA), GH_TOKEN, optional RELEASE_VERSION,
RELEASE_BUNDLE (path to the release bundle JSON: image digests, SBOM, vulnerability results, review status).
`python scripts/ci/verify_release_gate.py --self-test` runs the offline checks without network or environment.
"""
import argparse
import io
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from release_gate import DEFAULT_TRUSTED_REFS, Policy, evaluate_with_evidence, parse_deferrals, parse_junit  # noqa: E402

POLICY_PATH = pathlib.Path("docs/evidence/release_policy.json")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # type: ignore[no-untyped-def]
        return None


def api(repo: str, token: str, path: str):  # type: ignore[no-untyped-def]
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/{path}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310  (fixed https host)
        return json.load(r)


def paged(repo: str, token: str, path: str, key: str) -> list[dict]:
    out: list[dict] = []
    for page in range(1, 20):
        sep = "&" if "?" in path else "?"
        items = api(repo, token, f"{path}{sep}per_page=100&page={page}")[key]
        out += items
        if len(items) < 100:
            break
    return out


def download_artifact(repo: str, token: str, run_id: int, name: str) -> dict[str, bytes] | None:
    arts = [a for a in paged(repo, token, f"actions/runs/{run_id}/artifacts", "artifacts") if a["name"] == name and not a["expired"]]
    if not arts:
        return None
    req = urllib.request.Request(arts[0]["archive_download_url"], headers={"Authorization": f"Bearer {token}"})
    try:
        opener = urllib.request.build_opener(_NoRedirect)
        opener.open(req, timeout=60)  # noqa: S310
        return None
    except urllib.error.HTTPError as exc:
        if exc.code not in (301, 302, 303, 307):
            raise
        location = exc.headers["Location"]
    if not location.startswith("https://"):
        return None
    with urllib.request.urlopen(location, timeout=120) as r:  # noqa: S310  (https only, no token forwarded)
        zf = zipfile.ZipFile(io.BytesIO(r.read()))
    return {n: zf.read(n) for n in zf.namelist()}


def main() -> int:
    repo, sha, token = os.environ["REPO"], os.environ["SHA"], os.environ["GH_TOKEN"]
    version = os.environ.get("RELEASE_VERSION", "")
    policy_text = POLICY_PATH.read_text(encoding="utf-8")
    policy = Policy.load(policy_text)
    raw = json.loads(policy_text)
    trusted = tuple(raw.get("trusted_refs", DEFAULT_TRUSTED_REFS))
    dpath = pathlib.Path("docs/evidence/stage_deferrals.csv")
    deferrals = parse_deferrals(dpath.read_text(encoding="utf-8")) if dpath.exists() else []
    all_runs = paged(repo, token, f"actions/runs?head_sha={sha}", "workflow_runs")
    jobs: dict[str, dict[str, str | None]] = {}
    runs: dict[str, dict[str, object] | None] = {}
    run_ids: dict[str, int] = {}
    for wf in sorted({k.split("/")[0] for k in policy.stages}):
        cands = sorted(
            (r for r in all_runs if str(r.get("path", "")).split("@")[0] == f".github/workflows/{wf}.yml"),
            key=lambda r: r["created_at"],
            reverse=True,
        )
        if not cands:
            runs[wf] = None
            continue
        r = cands[0]
        runs[wf] = {k: r.get(k) for k in ("path", "head_sha", "status", "conclusion", "run_attempt")}
        if "@" not in str(r.get("path", "")):  # push runs report the bare path; rebuild the ref from the branch
            runs[wf]["path"] = f"{r.get('path', '')}@refs/heads/{r.get('head_branch', '')}"  # type: ignore[index]
        run_ids[wf] = r["id"]
        jobs[wf] = {j["name"]: j["conclusion"] for j in paged(repo, token, f"actions/runs/{r['id']}/jobs?filter=latest", "jobs")}
    junit: dict[str, dict[str, object] | None] = {}
    indexes: dict[str, dict[str, object] | None] = {}
    for stage, spec in policy.stages.items():
        jspec = spec.get("junit")
        wf = stage.split("/")[0]
        if not isinstance(jspec, dict) or wf not in run_ids:
            continue
        files = download_artifact(repo, token, run_ids[wf], jspec["artifact"])
        data = (files or {}).get(jspec["file"])
        try:
            junit[stage] = parse_junit(data) if data is not None else None
        except ValueError:
            junit[stage] = {"cases": []}
        if jspec.get("index"):
            idx = (files or {}).get(jspec["index"])
            indexes[stage] = json.loads(idx) if idx else None
    ids_out = os.environ.get("RELEASE_GATE_RUN_IDS_OUT")
    if ids_out:  # lets later steps reuse the exact runs this verifier checked
        pathlib.Path(ids_out).write_text(json.dumps(run_ids), encoding="utf-8")
    bpath = pathlib.Path(os.environ.get("RELEASE_BUNDLE", "docs/evidence/release_bundle.json"))
    bundle = json.loads(bpath.read_text(encoding="utf-8")) if bpath.exists() else None
    ok, table, findings = evaluate_with_evidence(
        jobs, runs, junit, policy, deferrals, version, sha, bundle, bool(raw.get("require_release_bundle", True)), indexes, trusted
    )
    out = "\n".join(["| Stage | State |", "|---|---|"] + [f"| {k} | {v} |" for k, v in table])
    if findings:
        out += "\n\nFindings:\n" + "\n".join(f"- {f}" for f in findings)
    print(out)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(out + "\n")
    print("release gate:", "PASSED" if ok else "NOT PASSED")
    return 0 if ok else 1


def self_test() -> int:
    """Offline: the committed policy loads, every junit spec is complete, and an empty candidate does not pass."""
    policy = Policy.load(POLICY_PATH.read_text(encoding="utf-8"))
    for stage, spec in policy.stages.items():
        j = spec.get("junit")
        if isinstance(j, dict) and not (j.get("artifact") and j.get("file") and int(j.get("min_tests", 0)) >= 1):
            print(f"self-test FAILED: {stage} junit spec is incomplete")
            return 1
    ok, _, findings = evaluate_with_evidence({}, {}, {}, policy, [], "", "0" * 40)
    if ok or not findings:
        print("self-test FAILED: an empty candidate passed the gate")
        return 1
    print(f"self-test passed: {len(policy.stages)} stages, empty candidate rejected with {len(findings)} findings")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--self-test", action="store_true", help="run offline checks and exit")
    sys.exit(self_test() if ap.parse_args().self_test else main())
