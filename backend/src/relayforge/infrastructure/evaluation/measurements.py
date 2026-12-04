"""Derivation of the seven external evaluation metrics from stored suite output (EVAL-35, B3-04, B3-05).

`scripts/eval/collect_measurements.py` RUNS the suites and stores JUnit files and the T08 report. This module
only READS stored artifacts: it derives each metric from the recorded test outcomes and re-derives it for
`verify` and for the API, which attaches a measurement set to an evaluation run only after `verify_directory`
agrees with every stored hash. Standard library only, so the producer script and the API share one
implementation.

A count metric is the number of selected tests whose outcome was FAILED or ERROR, plus every collection error
of a suite the metric draws on (a module that fails to import is a failure, never a silent drop). Its
denominator is the number of selected tests that ran plus those collection errors. A selected test that was
skipped, fewer executed tests than the floor, a suite whose pytest exit code is not 0 or 1, or an exit code
that contradicts the recorded outcomes leaves the metric unmeasured: it is left out and the engine reports it
unknown. Nothing is ever filled with a default of 0.
"""

from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET  # noqa: S405 - parses JUnit files the producer or CI wrote itself
from dataclasses import dataclass
from pathlib import Path
from typing import Any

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


ACCEPTED_EXIT_CODES = (
    0,
    1,
)  # pytest: 0 all passed, 1 some tests failed. Any other code is not a measurement.


@dataclass(frozen=True)
class Case:
    suite: str
    test_id: str
    file: str
    name: str
    status: str
    collection_error: bool = False


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_junit(suite: str, path: Path) -> list[Case]:
    cases: list[Case] = []
    try:
        root = ET.parse(path).getroot()  # noqa: S314
    except ET.ParseError as exc:
        raise ValueError(f"{path.name}: the JUnit file cannot be parsed") from exc
    for tc in root.iter("testcase"):
        status = PASSED
        for child in tc:
            if child.tag in ("failure", "error"):
                status = FAILED
                break
            if child.tag == "skipped":
                status = SKIPPED
        classname = tc.get("classname", "")
        if not classname:
            # pytest reports a module that fails to import as an error testcase with no class name. It
            # belongs to no selector, so it would be dropped silently. It counts against every metric of
            # its suite instead.
            if status == FAILED:
                name = tc.get("name", "")
                cases.append(Case(suite, f"collection::{name}", "", name, FAILED, collection_error=True))
            continue
        module = classname.replace(".", "/")
        module_file = module.rsplit("/", 1)[-1] + ".py"
        cases.append(
            Case(suite, f"{module}.py::{tc.get('name', '')}", module_file, tc.get("name", ""), status)
        )
    return cases


def _select(metric: CountMetric, cases: list[Case]) -> list[Case]:
    chosen: dict[str, Case] = {}
    for sel in metric.selectors:
        for c in cases:
            if (
                c.suite == sel.suite
                and not c.collection_error
                and c.file == sel.file
                and re.match(sel.name, c.name)
            ):
                chosen[c.test_id] = c
    return sorted(chosen.values(), key=lambda c: c.test_id)


def _suite_problem(suite: str, meta: dict[str, Any] | None, cases: list[Case]) -> str | None:
    """Why the recorded outcomes of a suite can not be trusted as a measurement, or None."""
    if meta is None or "junit" not in meta:
        return f"suite {suite} produced no JUnit file"
    code = meta.get("pytest_exit_code")
    if code not in ACCEPTED_EXIT_CODES:
        return f"suite {suite} ended with pytest exit code {code}, not 0 or 1"
    failed = any(c.status == FAILED for c in cases if c.suite == suite)
    if code == 0 and failed:
        return f"suite {suite} exit code 0 contradicts the failures in its JUnit file"
    if code == 1 and not failed:
        return f"suite {suite} exit code 1 but its JUnit file records no failure"
    return None


def _ref(reports: dict[str, dict[str, str]]) -> tuple[str, str]:
    lines = "\n".join(f"{k}:{reports[k]['sha256']}" for k in sorted(reports))
    digest = hashlib.sha256(lines.encode()).hexdigest()
    return digest, "+".join(
        f"{k}:{reports[k]['file']}#sha256={reports[k]['sha256'][:16]}" for k in sorted(reports)
    )


def derive(
    artifacts: Path, suites_meta: dict[str, dict[str, Any]], commit: str, timestamp: str
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Derive the measurements from stored JUnit and report files.

    Returns (measurements, unmeasured reasons)."""
    cases: list[Case] = []
    for suite, meta in suites_meta.items():
        if "junit" not in meta:
            continue
        junit = artifacts / meta["junit"]
        if junit.is_file():
            if sha256_file(junit) != meta.get("junit_sha256"):
                raise ValueError(f"{junit.name}: file hash differs from the recorded hash")
            cases += parse_junit(suite, junit)
    measured: dict[str, dict[str, Any]] = {}
    unmeasured: dict[str, str] = {}

    def reports_of(suites: set[str]) -> dict[str, dict[str, str]]:
        return {
            s: {"file": suites_meta[s]["junit"], "sha256": suites_meta[s]["junit_sha256"]} for s in suites
        }

    for name, metric in METRICS.items():
        chosen = _select(metric, cases)
        suites_used = {c.suite for c in chosen}
        wanted = {s.suite for s in metric.selectors}
        if suites_used != wanted:
            unmeasured[name] = f"no executed test from suite(s) {sorted(wanted - suites_used)}"
            continue
        problem = next(
            (p for s in sorted(wanted) if (p := _suite_problem(s, suites_meta.get(s), cases))), None
        )
        if problem:
            unmeasured[name] = problem
            continue
        collection = [c for c in cases if c.collection_error and c.suite in wanted]
        skipped = [c.test_id for c in chosen if c.status == SKIPPED]
        if skipped:
            unmeasured[name] = f"{len(skipped)} selected tests were skipped, a skip is not a pass"
            continue
        if len(chosen) < metric.floor:
            unmeasured[name] = f"only {len(chosen)} selected tests ran, the declared floor is {metric.floor}"
            continue
        failed = sum(c.status == FAILED for c in chosen) + len(collection)
        reports = reports_of(suites_used)
        digest, ref = _ref(reports)
        measured[name] = {
            "value": failed,
            "numerator": failed,
            "denominator": len(chosen) + len(collection),
            "unit": "failed, errored and uncollectable tests / selected tests run and uncollectable",
            "method": metric.note,
            "suites": sorted(suites_used),
            "test_ids": [c.test_id for c in chosen] + [c.test_id for c in collection],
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
    problem = _suite_problem("privacy", meta, cases)
    if problem:
        return problem
    if any(c.collection_error for c in cases if c.suite == "privacy"):
        return "the privacy suite has a collection error, so its report is not trusted"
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


def verify_directory(directory: Path) -> dict[str, dict[str, Any]]:
    """Re-derive every entry from the stored artifacts and return the engine map.

    Raises ValueError on any difference. It is the only way a measurement set reaches an evaluation run."""
    try:
        doc = json.loads((directory / "measurements.json").read_text())
        engine = json.loads((directory / "external_measurements.json").read_text())
    except (OSError, ValueError) as exc:
        raise ValueError("the measurement set is unreadable") from exc
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise ValueError("unknown measurement schema")
    try:
        again, unmeasured = derive(directory, doc["suites"], doc["commit_sha"], doc["collected_at"])
    except (KeyError, TypeError) as exc:
        raise ValueError("the measurement set is malformed") from exc
    if again != doc["measurements"] or unmeasured != doc["unmeasured"]:
        raise ValueError("stored measurements differ from the values derived from the stored artifacts")
    if engine != {k: again[k] for k in sorted(again)}:
        raise ValueError("external_measurements.json differs from measurements.json")
    return dict(engine)


def commit_matches(commit: str, version: str) -> bool:
    """True when the application version names the measured commit (a full SHA or an unambiguous prefix)."""
    version, commit = version.strip().lower(), commit.strip().lower()
    return len(version) >= 7 and bool(commit) and (commit.startswith(version) or version.startswith(commit))


def load_measurement_set(
    directory: Path, *, app_version: str
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Verify a measurement directory and return (engine map, attestation) for an evaluation run (B3-04).

    `verify_directory` re-derives every value from the stored JUnit and report files, so an edited number or
    artifact is refused. When the application version is known it must name the measured commit."""
    engine = verify_directory(directory)
    attestation = attestation_of(directory)
    known = app_version.strip().lower() not in ("", "unknown")
    if known and not commit_matches(attestation["commit_sha"], app_version):
        raise ValueError("the measurements were collected on another commit than the running application")
    attestation["commit_bound"] = known
    return engine, attestation


def attestation_of(directory: Path) -> dict[str, Any]:
    """What an evaluation run records about the verified set: file hashes, commit and cleanliness."""
    doc = json.loads((directory / "measurements.json").read_text())
    return {
        "schema": SCHEMA,
        "commit_sha": str(doc["commit_sha"]),
        "worktree_dirty": bool(doc["worktree_dirty"]),
        "collected_at": str(doc["collected_at"]),
        "measurements_sha256": sha256_file(directory / "measurements.json"),
        "external_measurements_sha256": sha256_file(directory / "external_measurements.json"),
        "report_hashes": {
            suite: {k: meta[k] for k in ("junit_sha256", "t08_report_sha256") if k in meta}
            for suite, meta in sorted(doc["suites"].items())
        },
    }
