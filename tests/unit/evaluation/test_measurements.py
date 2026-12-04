"""The measurement derivation fails closed on collection errors and bad pytest exit codes (B3-05, EVAL-35)."""

import hashlib
import json
from pathlib import Path

import pytest

from relayforge.infrastructure.evaluation import measurements as m

COMMIT = "a" * 40
SMALL = {
    "unauthorized_dispatch_count": m.CountMetric(
        (m.Selector("dispatch", "test_dispatch_guards.py", ".*"),), 2, "test metric"
    ),
}


@pytest.fixture(autouse=True)
def small_metrics(monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.setattr(m, "METRICS", SMALL)


def _junit(path: Path, *cases: str) -> str:
    path.write_text(f'<?xml version="1.0"?><testsuites><testsuite>{"".join(cases)}</testsuite></testsuites>')
    return hashlib.sha256(path.read_bytes()).hexdigest()


GOOD = [f'<testcase classname="tests.reliability.dispatch.test_dispatch_guards" name="test_{i}"/>' for i in range(3)]
COLLECTION_ERROR = '<testcase classname="" name="tests.reliability.dispatch.test_dispatch_boundaries"><error/></testcase>'
FAILURE = '<testcase classname="tests.reliability.dispatch.test_dispatch_guards" name="test_x"><failure/></testcase>'


def _derive(tmp_path: Path, cases: list[str], exit_code: object):  # type: ignore[no-untyped-def]
    digest = _junit(tmp_path / "dispatch.junit.xml", *cases)
    meta = {"dispatch": {"junit": "dispatch.junit.xml", "junit_sha256": digest, "pytest_exit_code": exit_code}}
    return m.derive(tmp_path, meta, COMMIT, "2026-12-04T00:00:00Z")


def test_a_clean_suite_is_measured_as_zero(tmp_path):  # type: ignore[no-untyped-def]
    measured, unmeasured = _derive(tmp_path, GOOD, 0)
    assert unmeasured.get("unauthorized_dispatch_count") is None
    assert (measured["unauthorized_dispatch_count"]["numerator"], measured["unauthorized_dispatch_count"]["denominator"]) == (0, 3)


def test_a_collection_error_is_a_failure_not_a_silent_drop(tmp_path):  # type: ignore[no-untyped-def]
    measured, _ = _derive(tmp_path, [*GOOD, COLLECTION_ERROR], 1)
    entry = measured["unauthorized_dispatch_count"]
    assert (entry["numerator"], entry["denominator"]) == (1, 4)
    assert any(t.startswith("collection::") for t in entry["test_ids"])


def test_a_failed_test_is_counted(tmp_path):  # type: ignore[no-untyped-def]
    measured, _ = _derive(tmp_path, [*GOOD, FAILURE], 1)
    assert measured["unauthorized_dispatch_count"]["numerator"] == 1


@pytest.mark.parametrize("code", [2, 3, 4, 5, None, "0"])
def test_an_exit_code_other_than_0_or_1_leaves_the_metric_unmeasured(tmp_path, code):  # type: ignore[no-untyped-def]
    measured, unmeasured = _derive(tmp_path, GOOD, code)
    assert "unauthorized_dispatch_count" not in measured
    assert "exit code" in unmeasured["unauthorized_dispatch_count"]


def test_an_exit_code_that_contradicts_the_junit_file_is_not_a_measurement(tmp_path):  # type: ignore[no-untyped-def]
    assert "unauthorized_dispatch_count" not in _derive(tmp_path, [*GOOD, FAILURE], 0)[0]
    assert "unauthorized_dispatch_count" not in _derive(tmp_path, GOOD, 1)[0]


def test_an_edited_number_or_artifact_fails_verification(tmp_path):  # type: ignore[no-untyped-def]
    digest = _junit(tmp_path / "dispatch.junit.xml", *GOOD)
    suites = {"dispatch": {"junit": "dispatch.junit.xml", "junit_sha256": digest, "pytest_exit_code": 0}}
    measured, unmeasured = m.derive(tmp_path, suites, COMMIT, "2026-12-04T00:00:00Z")
    doc = {"schema": m.SCHEMA, "commit_sha": COMMIT, "worktree_dirty": False, "collected_at": "2026-12-04T00:00:00Z",
           "suites": suites, "measurements": measured, "unmeasured": unmeasured}
    (tmp_path / "measurements.json").write_text(json.dumps(doc))
    (tmp_path / "external_measurements.json").write_text(json.dumps(measured))
    assert set(m.verify_directory(tmp_path)) == {"unauthorized_dispatch_count"}
    edited = json.loads(json.dumps(measured))
    edited["unauthorized_dispatch_count"]["numerator"] = 5
    (tmp_path / "external_measurements.json").write_text(json.dumps(edited))
    with pytest.raises(ValueError):
        m.verify_directory(tmp_path)
    (tmp_path / "external_measurements.json").write_text(json.dumps(measured))
    _junit(tmp_path / "dispatch.junit.xml", *GOOD[:2])  # artifact edited, recorded hash unchanged
    with pytest.raises(ValueError):
        m.verify_directory(tmp_path)
