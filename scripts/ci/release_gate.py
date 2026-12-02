"""Pure release-gate logic (RF-A01). No network, no environment. Tested by tests/ci/test_release_gate.py.

States per stage: VERIFIED, FAILED, BLOCKED, NOT_STARTED, DEFERRED.
A stage may be DEFERRED only if the release policy marks it deferrable AND a deferral entry has an owner
approval reference, a scope that names this stage and a release version that equals the version being
released. Mandatory stages (security, tenant isolation, privacy, authorization, audit, approval,
idempotency, reconciliation, recovery) are never deferrable, whatever a CSV says.
"""
from __future__ import annotations

import csv
import io
import json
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
