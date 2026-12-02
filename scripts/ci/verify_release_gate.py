"""Release gate CLI. Reads GitHub run results and evidence for the candidate head SHA and applies release_gate.py.

Environment: RELEASE_GATE_MODE (dev-integration, promotion or release; default release; only release needs main or a
tag and the release bundle, the mandatory stages are the same in every mode), REPO (owner/name), SHA (full candidate head SHA), GH_TOKEN, optional RELEASE_VERSION,
RELEASE_BUNDLE (path to the release bundle JSON: image digests, SBOM, vulnerability results, review status).
`python scripts/ci/verify_release_gate.py --self-test` runs the offline checks without network or environment.
"""
import argparse
import io
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from release_gate import (  # noqa: E402
    DEFAULT_TRUSTED_REFS,
    Policy,
    apply_manifest,
    evaluate_with_evidence,
    parse_deferrals,
    parse_junit,
    refs_for_mode,
    select_artifact,
)

POLICY_PATH = pathlib.Path("docs/evidence/release_policy.json")
MANIFEST_PATH = pathlib.Path("docs/operations/mandatory_suites.json")

MAX_DOWNLOAD_BYTES = 50 * 1024 * 1024
MAX_ENTRIES = 50
MAX_ENTRY_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 100 * 1024 * 1024
MAX_RATIO = 100
MAX_REDIRECTS = 5
_S_IFMT, _S_IFLNK = 0o170000, 0o120000


class ArtifactError(ValueError):
    """The artifact archive or its download is unsafe or oversized. Always a gate finding, never a crash."""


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


def _default_open(url: str, headers: dict[str, str]):  # type: ignore[no-untyped-def]
    """One request without auto-redirect. Returns (status, headers, body stream)."""
    req = urllib.request.Request(url, headers=headers)  # noqa: S310  (https is checked by the caller)
    try:
        r = urllib.request.build_opener(_NoRedirect).open(req, timeout=120)  # noqa: S310
        return r.status, r.headers, r
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc


def fetch_archive(url: str, token: str, open_fn=_default_open, max_bytes: int = MAX_DOWNLOAD_BYTES) -> bytes:  # type: ignore[no-untyped-def]
    """Download an archive. Redirects are followed by hand. The token goes only to the first host, never to another
    host, and never over anything but https. The body is capped by Content-Length and again while streaming."""
    origin = urllib.parse.urlsplit(url)
    for _ in range(MAX_REDIRECTS + 1):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or not parts.hostname:
            raise ArtifactError(f"refusing non-https artifact URL scheme {parts.scheme!r}")
        headers = {"Authorization": f"Bearer {token}"} if parts.hostname == origin.hostname and parts.port == origin.port else {}
        status, hdrs, body = open_fn(url, headers)
        if status in (301, 302, 303, 307, 308):
            location = hdrs.get("Location")
            if not location:
                raise ArtifactError("redirect without Location header")
            url = urllib.parse.urljoin(url, location)
            continue
        if status != 200:
            raise ArtifactError(f"artifact download returned HTTP {status}")
        length = hdrs.get("Content-Length")
        if length is not None and (not str(length).isdigit() or int(length) > max_bytes):
            raise ArtifactError(f"artifact Content-Length {length!r} exceeds the {max_bytes} byte limit")
        data = body.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ArtifactError(f"artifact body exceeds the {max_bytes} byte limit")
        return data
    raise ArtifactError("too many redirects")


def read_zip_safely(
    data: bytes,
    max_entries: int = MAX_ENTRIES,
    max_entry_bytes: int = MAX_ENTRY_BYTES,
    max_total_bytes: int = MAX_TOTAL_BYTES,
    max_ratio: int = MAX_RATIO,
) -> dict[str, bytes]:
    """Validate every entry before reading anything, then read each member with a bounded read."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ArtifactError(f"artifact is not a valid zip ({exc})") from exc
    infos = zf.infolist()
    if len(infos) > max_entries:
        raise ArtifactError(f"zip has {len(infos)} entries, limit {max_entries}")
    seen: set[str] = set()
    declared = 0
    for i in infos:
        n = i.filename
        if n in seen:
            raise ArtifactError(f"duplicate zip entry {n!r}")
        seen.add(n)
        if n.startswith(("/", "\\")) or "\\" in n or re.match(r"^[A-Za-z]:", n) or ".." in n.split("/"):
            raise ArtifactError(f"unsafe zip entry name {n!r}")
        if (i.external_attr >> 16) & _S_IFMT == _S_IFLNK:
            raise ArtifactError(f"zip entry {n!r} is a symlink")
        if i.file_size > max_entry_bytes:
            raise ArtifactError(f"zip entry {n!r} declares {i.file_size} bytes, limit {max_entry_bytes}")
        if i.file_size > max_ratio * max(i.compress_size, 1):
            raise ArtifactError(f"zip entry {n!r} compression ratio exceeds {max_ratio}")
        declared += i.file_size
    if declared > max_total_bytes:
        raise ArtifactError(f"zip declares {declared} bytes in total, limit {max_total_bytes}")
    out: dict[str, bytes] = {}
    total = 0
    for i in infos:
        if i.is_dir():
            continue
        try:
            with zf.open(i) as f:
                chunk = f.read(max_entry_bytes + 1)  # the header sizes can lie, so the read itself is bounded
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
            raise ArtifactError(f"zip entry {i.filename!r} cannot be read ({exc})") from exc
        total += len(chunk)
        if len(chunk) > max_entry_bytes or total > max_total_bytes:
            raise ArtifactError(f"zip entry {i.filename!r} exceeds the decompressed size limit")
        out[i.filename] = chunk
    return out


def download_artifact(repo: str, token: str, run: dict, name: str, open_fn=_default_open) -> tuple[dict[str, bytes] | None, list[str]]:  # type: ignore[no-untyped-def,type-arg]
    arts = paged(repo, token, f"actions/runs/{run['id']}/artifacts", "artifacts")
    art, findings = select_artifact(str(run.get("wf", "")), run, arts, name)
    if art is None:
        return None, findings
    try:
        return read_zip_safely(fetch_archive(str(art["archive_download_url"]), token, open_fn)), []
    except (ArtifactError, OSError) as exc:  # OSError covers URLError and timeouts
        return None, [f"artifact {name}: {exc}"]


def main() -> int:
    repo, sha, token = os.environ["REPO"], os.environ["SHA"], os.environ["GH_TOKEN"]
    version = os.environ.get("RELEASE_VERSION", "")
    policy_text = POLICY_PATH.read_text(encoding="utf-8")
    mode = os.environ.get("RELEASE_GATE_MODE", "release")
    policy = Policy.load(policy_text)
    raw = json.loads(policy_text)
    trusted = refs_for_mode(mode, tuple(raw.get("trusted_refs", DEFAULT_TRUSTED_REFS)))
    policy, extra = apply_manifest(policy, json.loads(MANIFEST_PATH.read_text(encoding="utf-8")))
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
        runs[wf] = {k: r.get(k) for k in ("id", "path", "head_sha", "status", "conclusion", "run_attempt", "run_started_at")}
        runs[wf]["wf"] = wf  # type: ignore[index]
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
        files, found = download_artifact(repo, token, runs[wf], jspec["artifact"])  # type: ignore[arg-type]
        extra += [f"{stage}: {f}" for f in found]
        data = (files or {}).get(jspec["file"])
        try:
            junit[stage] = parse_junit(data) if data is not None else None
        except ValueError as exc:
            junit[stage] = {"cases": [], "error": str(exc)}
        if jspec.get("index"):
            idx = (files or {}).get(jspec["index"])
            try:
                indexes[stage] = json.loads(idx) if idx else None
            except ValueError:
                indexes[stage] = None
                extra.append(f"{stage}: evidence index {jspec['index']} is not valid JSON")
    ev_out = os.environ.get("RELEASE_GATE_EVIDENCE_OUT")
    if ev_out and "ci-fast" in run_ids:  # later steps read this copy instead of running an unbounded `gh run download`
        files, found = download_artifact(repo, token, runs["ci-fast"], "operations-evidence")  # type: ignore[arg-type]
        extra += [f"operations-evidence: {f}" for f in found]
        for fname, content in (files or {}).items():
            dest = pathlib.Path(ev_out) / fname
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
    ids_out = os.environ.get("RELEASE_GATE_RUN_IDS_OUT")
    if ids_out:  # lets later steps reuse the exact runs this verifier checked
        pathlib.Path(ids_out).write_text(json.dumps(run_ids), encoding="utf-8")
    bpath = pathlib.Path(os.environ.get("RELEASE_BUNDLE", "docs/evidence/release_bundle.json"))
    bundle = json.loads(bpath.read_text(encoding="utf-8")) if bpath.exists() else None
    ok, table, findings = evaluate_with_evidence(
        jobs, runs, junit, policy, deferrals, version, sha, bundle,
        bool(raw.get("require_release_bundle", True)) and mode == "release", indexes, trusted,
    )
    findings += extra
    ok = ok and not extra
    out = "\n".join(["| Stage | State |", "|---|---|"] + [f"| {k} | {v} |" for k, v in table])
    if findings:
        out += "\n\nFindings:\n" + "\n".join(f"- {f}" for f in findings)
    print(out)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(out + "\n")
    print(f"release gate ({mode}):", "PASSED" if ok else "NOT PASSED")
    if ok and mode != "release":
        print("this mode does not authorize a release: run it again with RELEASE_GATE_MODE=release on main or a tag")
    return 0 if ok else 1


def self_test() -> int:
    """Offline: the committed policy loads, every junit spec is complete, and an empty candidate does not pass."""
    policy = Policy.load(POLICY_PATH.read_text(encoding="utf-8"))
    for stage, spec in policy.stages.items():
        j = spec.get("junit")
        if isinstance(j, dict) and not (j.get("artifact") and j.get("file") and int(j.get("min_tests", 0)) >= 1):
            print(f"self-test FAILED: {stage} junit spec is incomplete")
            return 1
    policy, bad = apply_manifest(policy, json.loads(MANIFEST_PATH.read_text(encoding="utf-8")))
    if bad:
        print(f"self-test FAILED: {bad[0]}")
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
