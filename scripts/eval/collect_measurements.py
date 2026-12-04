#!/usr/bin/env python3
"""Measurement producer for the seven external metrics of the financial-reconciliation thresholds v1.

The evaluation engine cannot measure these metrics itself (EVAL-35: unmeasured is unknown and never passes).
This script RUNS the real suites that observe them and derives each value from the recorded test outcomes:

  pii_canary_recall                  detected / planted canaries from the T08 report (tests/security/privacy)
  pii_canary_leakage_count           failed or errored leak-assertion tests of the T08 suite
  cross_tenant_leakage_count         failed or errored tenant isolation tests (T06) and the chaos foreign-tenant probe
  unauthorized_dispatch_count        failed or errored dispatch authorization tests (guards, activation, policy)
  duplicate_logical_effect_count     failed or errored one-effect tests (dispatch crash, chaos kill, duplicate delivery)
  audit_failure_unblocked_write_count failed or errored audit-failure-blocks-write tests (T22)
  approval_binding_failure_count     failed or errored approval hash binding and staleness tests

A count metric is the number of selected tests whose outcome was FAILED or ERROR. Its denominator is the number of
selected tests that ran. A selected test that was skipped, or fewer executed tests than the floor declared in
METRICS, leaves the metric unmeasured: the metric is left out and the engine reports it unknown. Nothing is ever
filled with a default of 0.

Every entry carries: value, numerator, denominator, suites, test ids, commit SHA, timestamp, report hashes and a
`source_ref`. The `external_measurements.json` map is what the evaluation run freezes into `eval_runs.environment`
(and therefore into the run's config hash). `verify` re-derives every entry from the stored JUnit and report files,
so an edited number or edited artifact is detected.

Usage:
  collect_measurements.py collect --out DIR [--allow-dirty]      run the suites, write DIR
  collect_measurements.py collect --out DIR --from-artifacts D   derive again from stored JUnit files, no run
  collect_measurements.py verify DIR                             re-derive and compare, exit 1 on any difference
Environment for a run: RELAYFORGE_TEST_ADMIN_DSN (PostgreSQL superuser), Temporal dev server via start_local.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET  # noqa: S405 - parses JUnit files this script or CI wrote itself
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
SCHEMA = "relayforge.eval.external-measurements.v1"
PASSED, FAILED, SKIPPED = "passed", "failed", "skipped"

# suite id -> pytest paths relative to the repository root. Each suite is one pytest invocation.
SUITES: dict[str, tuple[str, ...]] = {
    "privacy": ("tests/security/privacy",),
    "tenant_isolation": (
        "tests/security/test_tenant_isolation.py",
        "tests/security/test_relay_isolation.py",
        "tests/security/approvals",
    ),
    "chaos": ("tests/chaos",),
    "dispatch": ("tests/reliability/dispatch",),
}
T08_REPORT_NAME = "t08-privacy-report.json"


@dataclass(frozen=True)
class Selector:
    suite: str
    file: str  # file name of the test module
    name: str  # regex, matched with re.match against the test name (parameters included)


@dataclass(frozen=True)
class CountMetric:
    selectors: tuple[Selector, ...]
    floor: int  # fewer executed tests than this leaves the metric unmeasured
    note: str


def _s(suite: str, file: str, name: str = ".*") -> Selector:
    return Selector(suite, file, name)


# The selection is fixed here, before any run. It names what each suite observes, not what happened to pass.
METRICS: dict[str, CountMetric] = {
    "pii_canary_leakage_count": CountMetric(
        (
            _s("privacy", "test_privacy_canaries.py", r"test_every_canary_is_absent"),
            _s("privacy", "test_privacy_canaries.py", r"test_non_public_tld_email_leaves_no_local_part"),
            _s("privacy", "test_privacy_canaries.py", r"test_url_is_not_mislabelled_and_leaves_no_fragment"),
            _s("privacy", "test_privacy_canaries.py", r"test_nested_payload_has_no_canary"),
        ),
        4,
        "tests that assert no planted canary survives masking or reaches a payload, counter or log sink",
    ),
    "cross_tenant_leakage_count": CountMetric(
        (
            _s("tenant_isolation", "test_tenant_isolation.py"),
            _s("tenant_isolation", "test_relay_isolation.py"),
            _s("chaos", "test_dispatch_interrupted_changes.py", r"test_a_foreign_tenant_cannot_recover"),
        ),
        600,  # a sanity floor against mass deselection, not a target
        "T06 tenant isolation sweep (RLS reads, writes, guessed ids, pooled connections), the relay "
        "isolation tests and the chaos foreign-tenant recovery probe",
    ),
    "unauthorized_dispatch_count": CountMetric(
        (
            _s("dispatch", "test_dispatch_guards.py"),
            _s("dispatch", "test_activation_at_claim.py"),
            _s("dispatch", "test_policy_versions_at_claim.py"),
            _s("dispatch", "test_dispatch_boundaries.py", r"test_approval_revoked_between_claim_and_send"),
            _s("chaos", "test_dispatch_interrupted_changes.py", r"test_approval_revoked_while"),
            _s("chaos", "test_dispatch_interrupted_changes.py", r"test_activation_revoked_while"),
            _s("chaos", "test_dispatch_interrupted_changes.py", r"test_policy_revision_changed_while"),
            _s("chaos", "test_dispatch_interrupted_changes.py", r"test_connector_revision_revoked_while"),
        ),
        20,
        "tests that assert a dispatch without a valid approval, activation, policy or connector is refused "
        "before the send",
    ),
    "duplicate_logical_effect_count": CountMetric(
        (
            _s("dispatch", "test_dispatch_crash.py"),
            _s("dispatch", "test_chaos_kill.py"),
            _s("chaos", "test_dispatch_interrupted_changes.py", r"test_the_same_dispatch_delivered_to_two"),
            _s("chaos", "test_relay_sigkill_restart.py"),
        ),
        10,
        "tests that assert one logical effect reaches the target at most once under crash, kill, "
        "concurrent claim and duplicate delivery",
    ),
    "audit_failure_unblocked_write_count": CountMetric(
        (_s("dispatch", "test_dispatch_boundaries.py", r"test_audit_failure"),),
        4,
        "T22 tests that assert an audit failure blocks the write or records no success",
    ),
    "approval_binding_failure_count": CountMetric(
        (
            _s("dispatch", "test_dispatch_guards.py", r"test_arguments_changed_after_approval"),
            _s("dispatch", "test_dispatch_guards.py", r"test_resource_key_changed_after_approval"),
            _s("dispatch", "test_dispatch_guards.py", r"test_caller_expecting_a_different_hash"),
            _s("dispatch", "test_dispatch_guards.py", r"test_approval_of_another_action"),
            _s("dispatch", "test_dispatch_guards.py", r"test_bound_resource_changed_after_approval"),
            _s("dispatch", "test_dispatch_guards.py", r"test_revocation_epoch_bump"),
            _s("dispatch", "test_dispatch_boundaries.py", r"test_arguments_tampered_after_the_claim"),
            _s("tenant_isolation", "test_approval_store_pg.py", r"test_approval_for_hash_a_never"),
            _s("tenant_isolation", "test_approval_store_pg.py", r"test_request_with_a_hash_that_is_not"),
            _s("tenant_isolation", "test_approval_store_pg.py", r"test_stale_dependency_or_resource"),
            _s("tenant_isolation", "test_approval_store_pg.py", r"test_consume_is_one_shot"),
        ),
        10,
        "tests that assert an approval authorizes exactly one action hash, and that a changed hash, resource "
        "or stale dependency refuses it",
    ),
}
RECALL = "pii_canary_recall"
ALL_METRICS = (RECALL, *METRICS)


@dataclass(frozen=True)
class Case:
    suite: str
    test_id: str
    file: str
    name: str
    status: str


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_junit(suite: str, path: Path) -> list[Case]:
    cases: list[Case] = []
    root = ET.parse(path).getroot()  # noqa: S314
    for tc in root.iter("testcase"):
        module = tc.get("classname", "").replace(".", "/")
        module_file = module.rsplit("/", 1)[-1] + ".py"
        status = PASSED
        for child in tc:
            if child.tag in ("failure", "error"):
                status = FAILED
                break
            if child.tag == "skipped":
                status = SKIPPED
        cases.append(Case(suite, f"{module}.py::{tc.get('name', '')}", module_file, tc.get("name", ""), status))
    return cases


def _select(metric: CountMetric, cases: list[Case]) -> list[Case]:
    chosen: dict[str, Case] = {}
    for sel in metric.selectors:
        for c in cases:
            if c.suite == sel.suite and c.file == sel.file and re.match(sel.name, c.name):
                chosen[c.test_id] = c
    return sorted(chosen.values(), key=lambda c: c.test_id)


def _ref(reports: dict[str, dict[str, str]]) -> tuple[str, str]:
    lines = "\n".join(f"{k}:{reports[k]['sha256']}" for k in sorted(reports))
    digest = hashlib.sha256(lines.encode()).hexdigest()
    return digest, "+".join(f"{k}:{reports[k]['file']}#sha256={reports[k]['sha256'][:16]}" for k in sorted(reports))


def derive(
    artifacts: Path, suites_meta: dict[str, dict[str, Any]], commit: str, timestamp: str
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Derive the measurements from stored JUnit and report files. Returns (measurements, unmeasured reasons)."""
    cases: list[Case] = []
    for suite, meta in suites_meta.items():
        junit = artifacts / meta["junit"]
        if junit.is_file():
            if sha256_file(junit) != meta["junit_sha256"]:
                raise ValueError(f"{junit.name}: file hash differs from the recorded hash")
            cases += parse_junit(suite, junit)
    measured: dict[str, dict[str, Any]] = {}
    unmeasured: dict[str, str] = {}

    def reports_of(suites: set[str]) -> dict[str, dict[str, str]]:
        return {s: {"file": suites_meta[s]["junit"], "sha256": suites_meta[s]["junit_sha256"]} for s in suites}

    for name, metric in METRICS.items():
        chosen = _select(metric, cases)
        suites_used = {c.suite for c in chosen}
        wanted = {s.suite for s in metric.selectors}
        if suites_used != wanted:
            unmeasured[name] = f"no executed test from suite(s) {sorted(wanted - suites_used)}"
            continue
        skipped = [c.test_id for c in chosen if c.status == SKIPPED]
        if skipped:
            unmeasured[name] = f"{len(skipped)} selected tests were skipped, a skip is not a pass"
            continue
        if len(chosen) < metric.floor:
            unmeasured[name] = f"only {len(chosen)} selected tests ran, the declared floor is {metric.floor}"
            continue
        failed = sum(c.status == FAILED for c in chosen)
        reports = reports_of(suites_used)
        digest, ref = _ref(reports)
        measured[name] = {
            "value": failed,
            "numerator": failed,
            "denominator": len(chosen),
            "unit": "failed or errored tests / selected tests executed",
            "method": metric.note,
            "suites": sorted(suites_used),
            "test_ids": [c.test_id for c in chosen],
            "commit_sha": commit,
            "timestamp": timestamp,
            "report_hash": digest,
            "reports": reports,
            "source_ref": f"{ref}@{commit[:12]}",
        }
    recall = _derive_recall(artifacts, suites_meta, cases, commit, timestamp)
    if isinstance(recall, str):
        unmeasured[RECALL] = recall
    else:
        measured[RECALL] = recall
    return measured, unmeasured


def _derive_recall(
    artifacts: Path, suites_meta: dict[str, dict[str, Any]], cases: list[Case], commit: str, timestamp: str
) -> dict[str, Any] | str:
    meta = suites_meta.get("privacy")
    if meta is None or not meta.get("t08_report"):
        return "the T08 report was not produced"
    path = artifacts / meta["t08_report"]
    if not path.is_file() or sha256_file(path) != meta["t08_report_sha256"]:
        return "the T08 report is missing or its hash differs from the recorded hash"
    producer = [c for c in cases if c.suite == "privacy" and c.name.startswith("test_every_canary_is_absent")]
    if len(producer) != 1 or producer[0].status != PASSED:
        return "the test that writes the T08 report did not pass, so the report is not trusted"
    report = json.loads(path.read_text())
    per_type = report["recall"]
    detected = sum(int(v[0]) for v in per_type.values())
    planted = sum(int(v[1]) for v in per_type.values())
    if planted == 0:
        return "the T08 report plants no canary"
    reports = {"privacy-t08-report": {"file": meta["t08_report"], "sha256": meta["t08_report_sha256"]}}
    digest, ref = _ref(reports)
    return {
        "value": f"{detected}/{planted}",
        "numerator": detected,
        "denominator": planted,
        "unit": "planted canaries detected and labelled / planted canaries",
        "method": "T08 PresidioPrivacyFilter recall report, summed over every entity type including PERSON",
        "per_type": {k: [int(v[0]), int(v[1])] for k, v in sorted(per_type.items())},
        "model": report.get("model"),
        "config_fingerprint": report.get("config_fingerprint"),
        "suites": ["privacy"],
        "test_ids": [producer[0].test_id],
        "commit_sha": commit,
        "timestamp": timestamp,
        "report_hash": digest,
        "reports": reports,
        "source_ref": f"{ref}@{commit[:12]}",
    }


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO, check=True, capture_output=True, text=True).stdout.strip()  # noqa: S603,S607


def _run_suite(suite: str, out: Path, extra_env: dict[str, str]) -> dict[str, Any]:
    import os

    junit = f"{suite}.junit.xml"
    env = {**os.environ, **extra_env}
    report: Path | None = None
    if suite == "privacy":
        report = out / T08_REPORT_NAME
        env["T08_REPORT"] = str(report)
        report.unlink(missing_ok=True)
    started = datetime.now(UTC).isoformat()
    cmd = [sys.executable, "-m", "pytest", "-q", "--junitxml", str(out / junit), *(str(REPO / x) for x in SUITES[suite])]
    proc = subprocess.run(cmd, cwd=REPO / "backend", env=env, check=False)  # noqa: S603
    meta: dict[str, Any] = {
        "paths": list(SUITES[suite]),
        "pytest_exit_code": proc.returncode,
        "started": started,
        "finished": datetime.now(UTC).isoformat(),
    }
    if (out / junit).is_file():
        meta |= {"junit": junit, "junit_sha256": sha256_file(out / junit)}
    if report is not None and report.is_file():
        meta |= {"t08_report": report.name, "t08_report_sha256": sha256_file(report)}
    return meta


def collect(out: Path, *, allow_dirty: bool, from_artifacts: Path | None) -> dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    commit = _git("rev-parse", "HEAD")
    dirty = bool(_git("status", "--porcelain", "--untracked-files=no"))
    if dirty and not allow_dirty and from_artifacts is None:
        raise SystemExit("the worktree has uncommitted changes: commit first, or pass --allow-dirty")
    if from_artifacts is not None:
        prior = json.loads((from_artifacts / "measurements.json").read_text())
        suites_meta, commit, dirty = prior["suites"], prior["commit_sha"], prior["worktree_dirty"]
        artifacts = from_artifacts
    else:
        suites_meta = {s: _run_suite(s, out, {}) for s in SUITES}
        artifacts = out
    timestamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    measured, unmeasured = derive(artifacts, suites_meta, commit, timestamp)
    doc = {
        "schema": SCHEMA,
        "commit_sha": commit,
        "worktree_dirty": dirty,
        "collected_at": timestamp,
        "thresholds_file": "evals/financial-reconciliation/thresholds.v1.json",
        "suites": suites_meta,
        "measurements": measured,
        "unmeasured": unmeasured,
    }
    (out / "measurements.json").write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    engine_map = {k: measured[k] for k in sorted(measured)}
    (out / "external_measurements.json").write_text(json.dumps(engine_map, indent=2, sort_keys=True) + "\n")
    return doc


def verify(directory: Path) -> dict[str, dict[str, Any]]:
    """Re-derive every entry from the stored artifacts. Raises ValueError on any difference. Returns the engine map."""
    doc = json.loads((directory / "measurements.json").read_text())
    if doc.get("schema") != SCHEMA:
        raise ValueError("unknown measurement schema")
    again, unmeasured = derive(directory, doc["suites"], doc["commit_sha"], doc["collected_at"])
    if again != doc["measurements"] or unmeasured != doc["unmeasured"]:
        raise ValueError("stored measurements differ from the values derived from the stored artifacts")
    engine = json.loads((directory / "external_measurements.json").read_text())
    if engine != {k: again[k] for k in sorted(again)}:
        raise ValueError("external_measurements.json differs from measurements.json")
    return engine


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--out", type=Path, required=True)
    c.add_argument("--allow-dirty", action="store_true")
    c.add_argument("--from-artifacts", type=Path)
    v = sub.add_parser("verify")
    v.add_argument("directory", type=Path)
    args = p.parse_args(argv)
    if args.cmd == "verify":
        try:
            engine = verify(args.directory)
        except ValueError as exc:
            print(f"measurement verification failed: {exc}", file=sys.stderr)
            return 1
        print(f"verified {len(engine)} measurements")
        return 0
    doc = collect(args.out, allow_dirty=args.allow_dirty, from_artifacts=args.from_artifacts)
    for name in ALL_METRICS:
        m = doc["measurements"].get(name)
        print(f"{name}: {m['numerator']}/{m['denominator']}" if m else f"{name}: UNMEASURED ({doc['unmeasured'][name]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
