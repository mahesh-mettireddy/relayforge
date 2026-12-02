"""Pure release-gate logic (RF-A01). No network, no environment. Tested by tests/ci/test_release_gate.py.

States per stage: VERIFIED, FAILED, BLOCKED, NOT_STARTED, DEFERRED.
A stage may be DEFERRED only if the release policy marks it deferrable AND a deferral entry has an owner
approval reference, a scope that names this stage and a release version that equals the version being
released. Mandatory stages (security, tenant isolation, privacy, authorization, audit, approval,
idempotency, reconciliation, recovery) are never deferrable, whatever a CSV says.
"""
from __future__ import annotations

import csv
import fnmatch
import io
import json
import re
import xml.etree.ElementTree as ET  # noqa: S405  (DOCTYPE and ENTITY are rejected before parsing)
from dataclasses import dataclass

VERIFIED, FAILED, BLOCKED, NOT_STARTED, DEFERRED = "VERIFIED", "FAILED", "BLOCKED", "NOT_STARTED", "DEFERRED"


@dataclass(frozen=True)
class Policy:
    stages: dict[str, dict[str, object]]  # "workflow/job" -> {"mandatory": bool, "deferrable": bool, "category": str}

    @staticmethod
    def load(text: str) -> "Policy":
        data = json.loads(text)
        stages = data["stages"]
        for key, spec in stages.items():
            if spec.get("deferrable") and spec.get("mandatory"):
                raise ValueError(f"{key}: a mandatory stage cannot be deferrable")
            if "/" not in key:
                raise ValueError(f"bad stage key {key}")
        return Policy(stages)


def classify(conclusion: str | None, blocked: bool) -> str:
    """Map one GitHub job conclusion to a state. Anything that is not success is not success."""
    if conclusion == "success":
        return VERIFIED
    if blocked:
        return BLOCKED
    if conclusion in (None, "", "skipped", "missing", "neutral", "stale"):
        return NOT_STARTED
    return FAILED  # failure, cancelled, timed_out, action_required, startup_failure, anything unknown


def parse_deferrals(text: str) -> list[dict[str, str]]:
    return [dict(r) for r in csv.DictReader(io.StringIO(text))]


def deferral_ok(stage: str, deferrals: list[dict[str, str]], policy: Policy, release_version: str) -> str | None:
    spec = policy.stages.get(stage)
    if not spec or spec.get("mandatory") or not spec.get("deferrable"):
        return None
    for d in deferrals:
        if (
            f"{d.get('workflow', '')}/{d.get('job', '')}" == stage
            and d.get("approval", "").strip()
            and d.get("owner", "").strip()
            and d.get("scope", "").strip() == stage
            and d.get("release_version", "").strip() == release_version
        ):
            return d["approval"].strip()
    return None


def evaluate(
    jobs: dict[str, dict[str, str | None]],
    policy: Policy,
    deferrals: list[dict[str, str]],
    release_version: str,
) -> tuple[bool, list[tuple[str, str]]]:
    """jobs: workflow -> {job: conclusion}. Returns (release_ok, [(stage, state)])."""
    table: list[tuple[str, str]] = []
    ok = True
    for stage in sorted(policy.stages):
        wf, job = stage.split("/", 1)
        got = jobs.get(wf, {})
        blocked = wf == "ci-eval" and job == "live-evals" and got.get("blocked-no-credentials") == "success"
        state = classify(got.get(job, "missing"), blocked)
        if state != VERIFIED:
            approval = deferral_ok(stage, deferrals, policy, release_version)
            if approval:
                state = f"{DEFERRED} ({approval})"
            else:
                ok = False
        table.append((stage, state))
    return ok, table


# ---------------------------------------------------------------------------------------------------------------
# Evidence layer (FEAT-002). evaluate() above trusts job conclusions. The functions below additionally require that
# the runs are trusted, complete, current, bound to the exact head SHA, and that suites really executed tests.
#
# Merge ref versus head SHA: pull_request runs execute on refs/pull/N/merge, so github.sha is a synthetic merge
# commit that no branch contains. The Actions API lists such runs under the PR head SHA (run["head_sha"]). Evidence
# producers therefore record head_sha (github.event.pull_request.head.sha, else github.sha) and may record the merge
# sha separately. The gate binds everything to the head SHA only and fails on any other value.
# ---------------------------------------------------------------------------------------------------------------

SHA_RE = re.compile(r"[0-9a-f]{40}")
DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
DEFAULT_TRUSTED_REFS = ("refs/heads/main", "refs/tags/v*")
# Gate modes. The mandatory stages, non-deferrability, SHA binding, JUnit and identity checks are identical in every
# mode. Only the ref trust and the release bundle differ, so a candidate can be proven before it reaches main (no
# bootstrap deadlock: release mode needs main, but main only exists after promotion passed).
MODES = ("dev-integration", "promotion", "release")
PRE_MERGE_REFS = ("refs/heads/*", "refs/pull/*/merge")


def refs_for_mode(mode: str, release_refs: tuple[str, ...] = DEFAULT_TRUSTED_REFS) -> tuple[str, ...]:
    if mode not in MODES:
        raise ValueError(f"unknown gate mode {mode!r}, expected one of {MODES}")
    return tuple(release_refs) if mode == "release" else PRE_MERGE_REFS


def parse_junit(data: bytes) -> dict[str, object]:
    """Summarise a JUnit file. Raises ValueError on unsafe or invalid XML."""
    if b"\x00" in data or data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        raise ValueError("JUnit file is not 8 bit encoded (NUL byte or UTF-16 BOM)")
    if b"<!doctype" in data[:4096].lower() or b"<!entity" in data.lower():
        raise ValueError("JUnit file contains DOCTYPE or ENTITY")
    try:
        root = ET.fromstring(data)  # noqa: S314
    except ET.ParseError as exc:
        raise ValueError(f"JUnit file is not valid XML ({exc})") from exc
    if root.tag not in ("testsuite", "testsuites"):
        raise ValueError(f"JUnit root element is {root.tag!r}, expected testsuite or testsuites")
    cases: list[dict[str, object]] = []
    for tc in root.iter("testcase"):
        cases.append({
            "id": f"{tc.get('classname', '')}::{tc.get('name', '')}",
            "classname": tc.get("classname", ""),
            "skipped": tc.find("skipped") is not None,
            "failed": tc.find("failure") is not None or tc.find("error") is not None,
        })
    return {"cases": cases}


def check_junit(stage: str, summary: dict[str, object] | None, spec: dict[str, object]) -> list[str]:
    """Findings for one stage's JUnit evidence. spec: {"min_tests": n, "classname_prefix": "", "allow_skips": {id: why}}."""
    if summary is None:
        return [f"{stage}: JUnit evidence is absent"]
    if summary.get("error"):
        return [f"{stage}: malformed JUnit evidence: {summary['error']}"]
    prefix = str(spec.get("classname_prefix", ""))
    allow = {k: v for k, v in dict(spec.get("allow_skips", {})).items() if str(v).strip()}  # type: ignore[call-overload]
    cases = [c for c in summary["cases"] if not prefix or c["classname"] == prefix or str(c["classname"]).startswith(prefix + ".")]  # type: ignore[attr-defined]
    out: list[str] = []
    executed = [c for c in cases if not c["skipped"]]
    if len(executed) < int(spec.get("min_tests", 1)):  # type: ignore[call-overload]
        out.append(f"{stage}: {len(executed)} executed tests under '{prefix}', need {spec.get('min_tests', 1)}")
    bad_skips = [c["id"] for c in cases if c["skipped"] and c["id"] not in allow]
    if bad_skips:
        out.append(f"{stage}: {len(bad_skips)} skipped mandatory tests without allowlisted justification, first {bad_skips[0]}")
    if any(c["failed"] for c in cases):
        out.append(f"{stage}: failed or errored tests in JUnit evidence")
    out += check_identities(stage, cases, spec.get("required_identities", []))
    return out


def check_identities(stage: str, cases: list[dict[str, object]], required: object) -> list[str]:
    """Every named identity ("classname::name") must be present, executed (not skipped) and not failed."""
    if not isinstance(required, list) or not all(isinstance(i, str) and i for i in required):
        return [f"{stage}: required_identities must be a list of non-empty strings"]
    by_id: dict[str, list[dict[str, object]]] = {}
    for c in cases:
        by_id.setdefault(str(c["id"]), []).append(c)
    out: list[str] = []
    for ident in required:
        found = by_id.get(ident)
        if not found:
            out.append(f"{stage}: required test identity {ident} is missing from the evidence")
        elif all(c["skipped"] for c in found):
            out.append(f"{stage}: required test identity {ident} was skipped")
        elif any(c["failed"] for c in found):
            out.append(f"{stage}: required test identity {ident} failed")
    return out


def apply_manifest(policy: "Policy", manifest: dict[str, object]) -> tuple["Policy", list[str]]:
    """Copy named identities from docs/operations/mandatory_suites.json onto the policy stage with the same JUnit file."""
    suites = manifest.get("suites")
    if not isinstance(suites, list) or not suites:
        return policy, ["mandatory suites manifest has no suites"]
    stages = {k: {**v, **({"junit": dict(v["junit"])} if isinstance(v.get("junit"), dict) else {})} for k, v in policy.stages.items()}  # type: ignore[call-overload,dict-item]
    out: list[str] = []
    for suite in suites:
        name = str(suite.get("name", "?")) if isinstance(suite, dict) else "?"
        if not isinstance(suite, dict) or not suite.get("junit"):
            out.append(f"mandatory suite {name}: malformed manifest entry")
            continue
        matched = [s for s in stages.values() if isinstance(s.get("junit"), dict) and s["junit"].get("file") == suite["junit"]]  # type: ignore[union-attr]
        if not matched:
            out.append(f"mandatory suite {name}: no policy stage reads {suite['junit']}")
        for s in matched:
            j = s["junit"]
            j["required_identities"] = list(suite.get("required_identities", []))  # type: ignore[index]
            j["min_tests"] = max(int(j.get("min_tests", 1)), int(suite.get("min_tests", 1)))  # type: ignore[index,call-overload]
    return Policy(stages), out  # type: ignore[arg-type]


def check_run(wf: str, run: dict[str, object] | None, head_sha: str, trusted_refs: tuple[str, ...] = DEFAULT_TRUSTED_REFS) -> list[str]:
    """run: {"path": ".github/workflows/x.yml@refs/...", "head_sha", "status", "conclusion", "run_attempt"}. Stale attempts are not checked here: the runs API returns the latest attempt, so a comparison would be a tautology."""
    if not run:
        return [f"{wf}: no workflow run for the candidate SHA"]
    out: list[str] = []
    path, _, ref = str(run.get("path", "")).partition("@")
    if path != f".github/workflows/{wf}.yml":
        out.append(f"{wf}: untrusted workflow identity path {path!r}")
    if not ref or not any(fnmatch.fnmatchcase(ref, p) for p in trusted_refs):
        out.append(f"{wf}: untrusted workflow ref {ref!r}")
    if run.get("head_sha") != head_sha:
        out.append(f"{wf}: run is for {run.get('head_sha')!r}, candidate head SHA is {head_sha}")
    if run.get("status") != "completed":
        out.append(f"{wf}: run status is {run.get('status')!r}, not completed")
    latest = run.get("latest_attempt")
    if latest is not None and run.get("run_attempt") != latest:
        out.append(f"{wf}: run attempt {run.get('run_attempt')!r} is not the latest attempt {latest!r}")
    return out


def select_artifact(
    wf: str, run: dict[str, object], artifacts: list[dict[str, object]], name: str
) -> tuple[dict[str, object] | None, list[str]]:
    """Pick the artifact that belongs to this run and its latest attempt. Anything older is rejected with a finding.

    run needs "id" and "run_started_at" (the start of the latest attempt, ISO 8601 UTC so strings sort). An artifact
    needs exact name, not expired, workflow_run.id equal to run id and created_at not before run_started_at.
    """
    out: list[str] = []
    good: list[dict[str, object]] = []
    for a in artifacts:
        if a.get("name") != name or a.get("expired"):
            continue
        wr = a.get("workflow_run")
        rid = wr.get("id") if isinstance(wr, dict) else None
        if rid != run.get("id"):
            out.append(f"{wf}: artifact {name} belongs to run {rid!r}, not run {run.get('id')!r}")
        elif str(a.get("created_at", "")) < str(run.get("run_started_at", "")) or not a.get("created_at"):
            out.append(f"{wf}: artifact {name} was created before the latest attempt started (older attempt)")
        else:
            good.append(a)
    if not good:
        return None, out or [f"{wf}: artifact {name} not found for the run"]
    return max(good, key=lambda a: str(a["created_at"])), []


def check_evidence_index(name: str, ev: dict[str, object] | None, run: dict[str, object] | None, head_sha: str) -> list[str]:
    """The producer-written evidence.json must repeat the head SHA and the run attempt of the run it came from."""
    if not ev:
        return [f"{name}: evidence index is absent"]
    out: list[str] = []
    recorded = ev.get("head_sha", ev.get("commit"))
    if not isinstance(recorded, str) or not SHA_RE.fullmatch(recorded):
        out.append(f"{name}: evidence head SHA {recorded!r} is not a full 40 character SHA")
    elif recorded != head_sha:
        out.append(f"{name}: evidence is for {recorded}, candidate head SHA is {head_sha}")
    if run is not None and ev.get("run_attempt") != run.get("run_attempt"):
        out.append(f"{name}: evidence run_attempt {ev.get('run_attempt')!r} differs from run attempt {run.get('run_attempt')!r}")
    return out


def _is_zero(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v == 0


def check_bundle(bundle: dict[str, object] | None, head_sha: str) -> list[str]:
    """Release bundle: image digests, SBOM, vulnerability results and review status, all for the head SHA."""
    if not bundle:
        return ["release bundle is absent"]
    out: list[str] = []
    if bundle.get("head_sha") != head_sha:
        out.append(f"release bundle is for {bundle.get('head_sha')!r}, candidate head SHA is {head_sha}")
    images = bundle.get("images")
    if not isinstance(images, dict) or not images:
        out.append("release bundle lists no image digests")
    else:
        out += [f"image {n}: digest {d!r} is not sha256:<64 hex>" for n, d in images.items() if not DIGEST_RE.fullmatch(str(d))]
    sbom = bundle.get("sbom")
    if not isinstance(sbom, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(sbom.get("sha256", ""))):
        out.append("release bundle has no SBOM with a sha256")
    vuln = bundle.get("vulnerabilities")
    if not isinstance(vuln, dict) or vuln.get("scanner") is None or not _is_zero(vuln.get("critical")) or not _is_zero(vuln.get("high")):
        out.append("release bundle vulnerability result is missing or has critical/high findings")
    review = bundle.get("review")
    if not isinstance(review, dict) or review.get("status") != "approved" or review.get("head_sha") != head_sha:
        out.append("review status is not approved for the candidate head SHA")
    return out


def evaluate_with_evidence(
    jobs: dict[str, dict[str, str | None]],
    runs: dict[str, dict[str, object] | None],
    junit: dict[str, dict[str, object] | None],
    policy: Policy,
    deferrals: list[dict[str, str]],
    release_version: str,
    head_sha: str,
    bundle: dict[str, object] | None = None,
    require_bundle: bool = True,
    indexes: dict[str, dict[str, object] | None] | None = None,
    trusted_refs: tuple[str, ...] = DEFAULT_TRUSTED_REFS,
) -> tuple[bool, list[tuple[str, str]], list[str]]:
    """evaluate() plus run identity, JUnit evidence per stage and the release bundle. Findings are never deferrable."""
    if not SHA_RE.fullmatch(head_sha):
        return False, [], [f"candidate head SHA {head_sha!r} is not a full 40 character SHA"]
    ok, table = evaluate(jobs, policy, deferrals, release_version)
    findings: list[str] = []
    for wf in sorted({s.split("/", 1)[0] for s in policy.stages}):
        findings += check_run(wf, runs.get(wf), head_sha, trusted_refs)
    for stage, spec in sorted(policy.stages.items()):
        jspec = spec.get("junit")
        if isinstance(jspec, dict):
            findings += check_junit(stage, junit.get(stage), jspec)
            if jspec.get("index"):
                findings += check_evidence_index(stage, (indexes or {}).get(stage), runs.get(stage.split("/", 1)[0]), head_sha)
    if require_bundle:
        findings += check_bundle(bundle, head_sha)
    return ok and not findings, table, findings
