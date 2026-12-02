"""TASK-49: the gate extension fails when a mandatory suite is missing, skipped, failing, tampered or from another commit."""
import hashlib
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts" / "ops"))
import release_gate_extension as rge  # noqa: E402

SHA = "a" * 40
OTHER = "b" * 40
MANIFEST = {"suites": [{"name": "operations", "junit": "operations-junit.xml", "classname_prefix": "tests.operations", "min_tests": 2}]}


def junit(cases: list[tuple[str, str]]) -> bytes:
    body = "".join(
        f'<testcase classname="{c}" name="t{i}">{extra}</testcase>' for i, (c, extra) in enumerate(cases)
    )
    return f'<testsuites><testsuite name="pytest">{body}</testsuite></testsuites>'.encode()


GOOD = junit([("tests.operations.test_a", ""), ("tests.operations.test_b.TestX", "")])


def run(xml=GOOD, commit=SHA, evidence_commit=SHA, manifest=MANIFEST, digest=None, required=("operations",)):
    ev = {"commit": evidence_commit, "artifacts": {"operations-junit.xml": digest or hashlib.sha256(xml).hexdigest()}}
    return rge.check(manifest, ev, {"operations-junit.xml": xml}, commit, required)


def test_passes_with_proven_suite():
    assert run() == []


def test_fails_when_suite_missing_from_manifest():
    assert any("not listed in the manifest" in f for f in run(manifest={"suites": []}))


def test_fails_when_junit_file_missing():
    ev = {"commit": SHA, "artifacts": {}}
    assert any("is missing" in f for f in rge.check(MANIFEST, ev, {}, SHA))


def test_fails_when_skipped():
    xml = junit([("tests.operations.a", "<skipped/>"), ("tests.operations.b", "")])
    assert any("skipped" in f for f in run(xml))


def test_fails_when_failing_or_error():
    xml = junit([("tests.operations.a", "<failure/>"), ("tests.operations.b", "<error/>")])
    assert any("failed or errored" in f for f in run(xml))


def test_fails_when_too_few_tests_or_other_suite_only():
    assert any("need at least" in f for f in run(junit([("tests.operations.a", "")])))
    assert any("need at least" in f for f in run(junit([("tests.unit.a", ""), ("tests.unit.b", ""), ("tests.operationsx.c", "")])))


def test_fails_when_evidence_is_from_different_commit():
    assert any("expected" in f for f in run(evidence_commit=OTHER))


def test_fails_when_commit_is_not_full_sha():
    assert run(commit="abc123")


def test_fails_when_artifact_tampered():
    assert any("sha256" in f for f in run(digest="0" * 64))


def test_rejects_entities_and_bad_xml():
    evil = b'<!DOCTYPE x [<!ENTITY a "b">]><testsuites/>'
    assert any("DOCTYPE" in f for f in run(evil))
    assert any("not valid XML" in f for f in run(b"<a"))


def test_cli_exit_codes(tmp_path):
    (tmp_path / "operations-junit.xml").write_bytes(GOOD)
    (tmp_path / "evidence.json").write_text(json.dumps({"commit": SHA, "artifacts": {"operations-junit.xml": hashlib.sha256(GOOD).hexdigest()}}))
    m = tmp_path / "manifest.json"
    m.write_text(json.dumps(MANIFEST))
    args = ["--manifest", str(m), "--evidence-dir", str(tmp_path)]
    assert rge.main([*args, "--commit", SHA]) == 0
    assert rge.main([*args, "--commit", OTHER]) == 1


def test_utf16_junit_with_doctype_is_refused():
    evil = '<?xml version="1.0" encoding="utf-16"?><!DOCTYPE x [<!ENTITY a "b">]><testsuites/>'.encode("utf-16")
    findings = run(xml=evil)
    assert findings and any("8 bit" in f for f in findings)
