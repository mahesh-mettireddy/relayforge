"""A synthetic measurement directory for tests of the evaluation and activation paths. Test code only.

It writes JUnit files and a T08 report that satisfy the selectors and floors of
`relayforge.infrastructure.evaluation.measurements`, then derives and stores the measurements exactly as
`scripts/eval/collect_measurements.py` does, so `verify_directory` and `load_measurement_set` accept it. The
artifacts are labelled synthetic. They exercise the ingestion code and are never evidence of a real suite run.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from relayforge.infrastructure.evaluation import measurements as m

COMMIT = "5afe5afe5afe5afe5afe5afe5afe5afe5afe5afe"
APP_VERSION = COMMIT[:12]
TIMESTAMP = "2026-12-04T00:00:00Z"
FILE_ROOT = {"privacy": "tests/security/privacy", "tenant_isolation": "tests/security", "chaos": "tests/chaos",
             "dispatch": "tests/reliability/dispatch"}


def _cases(suite: str, failing: set[str]) -> list[str]:
    out: list[str] = []
    selectors = {(s.suite, s.file, s.name) for metric in m.METRICS.values() for s in metric.selectors if s.suite == suite}
    for _, file, name in sorted(selectors):
        stem = file.removesuffix(".py")
        base = "test_synthetic" if name == ".*" else name
        for i in range(700 if name == ".*" else 6):
            test = base if name == "test_every_canary_is_absent" else f"{base}_{i}"
            if name == "test_every_canary_is_absent" and i:
                continue  # the one test that writes the T08 report
            body = "<failure/>" if f"{file}::{test}" in failing else ""
            out.append(f'<testcase classname="{FILE_ROOT[suite].replace("/", ".")}.{stem}" name="{test}">{body}</testcase>')
    return out


def build(directory: Path, *, failing: set[str] | None = None, dirty: bool = False,
          commit: str = COMMIT, recall: tuple[int, int] = (6, 6)) -> Path:
    """Write a valid measurement set into `directory`. `failing` is a set of `file::test` ids to record as failed."""
    failing = failing or set()
    directory.mkdir(parents=True, exist_ok=True)
    suites: dict[str, dict[str, Any]] = {}
    for suite in m.SUITES:
        cases = _cases(suite, failing)
        junit = directory / f"{suite}.junit.xml"
        junit.write_text(f'<?xml version="1.0"?><testsuites><testsuite>{"".join(cases)}</testsuite></testsuites>')
        has_failure = any("<failure/>" in c for c in cases)
        suites[suite] = {"paths": list(m.SUITES[suite]), "pytest_exit_code": 1 if has_failure else 0,
                         "junit": junit.name, "junit_sha256": hashlib.sha256(junit.read_bytes()).hexdigest()}
    report = directory / m.T08_REPORT_NAME
    report.write_text(json.dumps({"recall": {"EMAIL": list(recall)}, "model": "synthetic-fixture",
                                  "config_fingerprint": "synthetic"}))
    suites["privacy"] |= {"t08_report": report.name, "t08_report_sha256": hashlib.sha256(report.read_bytes()).hexdigest()}
    measured, unmeasured = m.derive(directory, suites, commit, TIMESTAMP)
    doc = {"schema": m.SCHEMA, "commit_sha": commit, "worktree_dirty": dirty, "collected_at": TIMESTAMP,
           "thresholds_file": "synthetic", "suites": suites, "measurements": measured, "unmeasured": unmeasured}
    (directory / "measurements.json").write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    (directory / "external_measurements.json").write_text(
        json.dumps({k: measured[k] for k in sorted(measured)}, indent=2, sort_keys=True) + "\n")
    return directory
