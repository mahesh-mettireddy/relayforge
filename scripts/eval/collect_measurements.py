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

The derivation lives in `relayforge.infrastructure.evaluation.measurements`, which the API uses too. A collection
error counts as a failure of every metric of its suite, a pytest exit code other than 0 or 1 leaves the metrics of
the suite unmeasured, and this command exits nonzero when any suite ended with a nonzero pytest exit code or any
metric is unmeasured. Nothing is ever filled with a default of 0.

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
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from relayforge.infrastructure.evaluation.measurements import (
    ALL_METRICS,
    SCHEMA,
    SUITES,
    T08_REPORT_NAME,
    derive,
    sha256_file,
    verify_directory,
)

REPO = Path(__file__).resolve().parents[2]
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
            engine = verify_directory(args.directory)
        except ValueError as exc:
            print(f"measurement verification failed: {exc}", file=sys.stderr)
            return 1
        print(f"verified {len(engine)} measurements")
        return 0
    doc = collect(args.out, allow_dirty=args.allow_dirty, from_artifacts=args.from_artifacts)
    for name in ALL_METRICS:
        m = doc["measurements"].get(name)
        print(f"{name}: {m['numerator']}/{m['denominator']}" if m else f"{name}: UNMEASURED ({doc['unmeasured'][name]})")
    bad = {s: m.get("pytest_exit_code") for s, m in doc["suites"].items() if m.get("pytest_exit_code") != 0}
    for suite, code in sorted(bad.items()):
        print(f"suite {suite}: pytest exit code {code}", file=sys.stderr)
    return 1 if bad or doc["unmeasured"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
