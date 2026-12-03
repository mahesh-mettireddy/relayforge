"""FEAT-002: the evidence layer fails on missing, skipped, empty, absent, wrong-commit, stale, excluded, failed and falsified input."""
import copy
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts" / "ci"))
from release_gate import (  # noqa: E402
    Policy,
    check_bundle,
    check_evidence_index,
    check_junit,
    check_run,
    evaluate_with_evidence,
    parse_junit,
)

HEAD = "a" * 40
MERGE = "c" * 40
OTHER = "b" * 40
JSPEC = {"artifact": "x", "file": "x.xml", "min_tests": 2, "classname_prefix": "tests.security", "allow_skips": {}}
POLICY = Policy({
    "ci-fast/docs": {"mandatory": True, "deferrable": False},
    "ci-security/security-suite": {"mandatory": True, "deferrable": False, "junit": JSPEC},
    "ci-fast/operations": {"mandatory": True, "deferrable": False, "junit": {**JSPEC, "classname_prefix": "tests.operations", "index": "evidence.json"}},
})


def xml(cases):
    body = "".join(f'<testcase classname="{c}" name="t{i}">{x}</testcase>' for i, (c, x) in enumerate(cases))
    return f'<testsuites><testsuite name="pytest">{body}</testsuite></testsuites>'.encode()


def good_junit(prefix):
    return parse_junit(xml([(f"{prefix}.test_a", ""), (f"{prefix}.test_b", "")]))


def run(wf, **kw):
    r = {"path": f".github/workflows/{wf}.yml@refs/heads/main", "head_sha": HEAD, "status": "completed",
         "conclusion": "success", "run_attempt": 1}
    r.update(kw)
    return r


def green():
    return dict(
        jobs={"ci-fast": {"docs": "success", "operations": "success"}, "ci-security": {"security-suite": "success"}},
        runs={"ci-fast": run("ci-fast"), "ci-security": run("ci-security")},
        junit={"ci-security/security-suite": good_junit("tests.security"), "ci-fast/operations": good_junit("tests.operations")},
        indexes={"ci-fast/operations": {"head_sha": HEAD, "commit": HEAD, "merge_sha": MERGE, "run_attempt": 1}},
        bundle={"head_sha": HEAD, "images": {"api": "sha256:" + "d" * 64}, "sbom": {"sha256": "e" * 64},
                "vulnerabilities": {"scanner": "grype", "critical": 0, "high": 0},
                "review": {"status": "approved", "head_sha": HEAD}},
    )


def gate(d, head=HEAD, require_bundle=True):
    return evaluate_with_evidence(d["jobs"], d["runs"], d["junit"], POLICY, [], "v1", head, d["bundle"], require_bundle, d["indexes"])


class Evidence(unittest.TestCase):
    def test_positive_complete_evidence_passes(self):
        ok, _, findings = gate(green())
        self.assertEqual(findings, [])
        self.assertTrue(ok)

    def test_merge_sha_is_not_the_candidate(self):
        # pull_request: github.sha is the merge commit, the gate is bound to the head SHA only
        self.assertFalse(gate(green(), head=MERGE)[0])
        d = green()
        d["indexes"]["ci-fast/operations"]["head_sha"] = MERGE
        d["indexes"]["ci-fast/operations"].pop("commit")
        self.assertFalse(gate(d)[0])

    def test_missing_job(self):
        d = green()
        del d["jobs"]["ci-security"]["security-suite"]
        self.assertFalse(gate(d)[0])

    def test_missing_workflow_run(self):
        d = green()
        d["runs"]["ci-security"] = None
        self.assertFalse(gate(d)[0])

    def test_skipped_job(self):
        d = green()
        d["jobs"]["ci-security"]["security-suite"] = "skipped"
        self.assertFalse(gate(d)[0])

    def test_failed_and_inconclusive_job(self):
        for c in ("failure", "cancelled", "timed_out", None, "neutral"):
            with self.subTest(c=c):
                d = green()
                d["jobs"]["ci-security"]["security-suite"] = c
                self.assertFalse(gate(d)[0])

    def test_run_still_in_progress(self):
        d = green()
        d["runs"]["ci-security"] = run("ci-security", status="in_progress")
        self.assertFalse(gate(d)[0])

    def test_zero_tests_collected(self):
        d = green()
        d["junit"]["ci-security/security-suite"] = parse_junit(xml([]))
        self.assertTrue(any("0 executed" in f for f in gate(d)[2]))
        self.assertFalse(gate(d)[0])

    def test_all_tests_skipped_counts_as_zero_executed(self):
        d = green()
        d["junit"]["ci-security/security-suite"] = parse_junit(xml([("tests.security.a", "<skipped/>"), ("tests.security.b", "<skipped/>")]))
        self.assertFalse(gate(d)[0])

    def test_absent_artifact(self):
        d = green()
        d["junit"]["ci-security/security-suite"] = None
        self.assertTrue(any("absent" in f for f in gate(d)[2]))
        d = green()
        d["indexes"]["ci-fast/operations"] = None
        self.assertFalse(gate(d)[0])

    def test_wrong_commit_evidence(self):
        d = green()
        d["indexes"]["ci-fast/operations"].update(head_sha=OTHER, commit=OTHER)
        self.assertFalse(gate(d)[0])
        d = green()
        d["runs"]["ci-security"] = run("ci-security", head_sha=OTHER)
        self.assertFalse(gate(d)[0])

    def test_stale_attempt(self):
        # The runs API returns the latest attempt, so staleness is caught through the evidence index attempt.
        d = green()
        d["indexes"]["ci-fast/operations"]["run_attempt"] = 0
        self.assertFalse(gate(d)[0])

    def test_excluded_suite_has_no_tests_under_required_prefix(self):
        d = green()
        d["junit"]["ci-security/security-suite"] = parse_junit(xml([("tests.unit.a", ""), ("tests.unit.b", ""), ("tests.unit.c", "")]))
        self.assertFalse(gate(d)[0])

    def test_failed_test_in_junit(self):
        d = green()
        d["junit"]["ci-security/security-suite"] = parse_junit(xml([("tests.security.a", ""), ("tests.security.b", "<failure/>")]))
        self.assertFalse(gate(d)[0])

    def test_skip_needs_allowlisted_justification(self):
        cases = [("tests.security.a", ""), ("tests.security.b", ""), ("tests.security.c", "<skipped/>")]
        s = parse_junit(xml(cases))
        self.assertTrue(check_junit("s", s, JSPEC))
        spec = {**JSPEC, "allow_skips": {"tests.security.c::t2": "needs a live provider, covered by ci-eval"}}
        self.assertEqual(check_junit("s", s, spec), [])
        spec = {**JSPEC, "allow_skips": {"tests.security.c::t2": "  "}}
        self.assertTrue(check_junit("s", s, spec))

    def test_falsified_evidence(self):
        for bad in (b"<!DOCTYPE x [<!ENTITY a 'b'>]><testsuites/>", b"not xml"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_junit(bad)
        d = green()
        d["indexes"]["ci-fast/operations"]["head_sha"] = "not-a-sha"
        d["indexes"]["ci-fast/operations"].pop("commit")
        self.assertFalse(gate(d)[0])

    def test_untrusted_workflow_identity(self):
        self.assertTrue(check_run("ci-security", run("ci-security", path=".github/workflows/evil.yml@refs/heads/x"), HEAD))
        self.assertTrue(check_run("ci-security", run("ci-security", path=".github/workflows/ci-security.yml@refs/heads/x"), HEAD, ("refs/heads/main",)))
        self.assertTrue(check_run("ci-security", run("ci-security", path=".github/workflows/ci-security.yml"), HEAD))
        self.assertEqual(check_run("ci-security", run("ci-security"), HEAD), [])

    def test_shipped_policy_trusts_only_main_and_release_tags(self):
        import json
        raw = json.loads((pathlib.Path(__file__).resolve().parents[2] / "docs" / "evidence" / "release_policy.json").read_text())
        self.assertEqual(raw["trusted_refs"], ["refs/heads/main", "refs/tags/v*"])
        for bad in ("refs/heads/feat/x", "refs/pull/7/merge", "refs/heads/main2"):
            with self.subTest(ref=bad):
                r = run("ci-security", path=f".github/workflows/ci-security.yml@{bad}")
                self.assertTrue(check_run("ci-security", r, HEAD, tuple(raw["trusted_refs"])))
        self.assertEqual(check_run("ci-security", run("ci-security"), HEAD, tuple(raw["trusted_refs"])), [])

    def test_utf16_junit_is_rejected(self):
        evil = '<?xml version="1.0" encoding="utf-16"?><!DOCTYPE x [<!ENTITY a "b">]><testsuites/>'
        for data in (evil.encode("utf-16"), evil.encode("utf-16-le")):
            with self.subTest(n=len(data)), self.assertRaises(ValueError):
                parse_junit(data)

    def test_classname_prefix_matches_whole_segments(self):
        s = parse_junit(xml([("tests.securityx.a", ""), ("tests.securityx.b", "")]))
        self.assertTrue(check_junit("s", s, JSPEC))

    def test_bundle_counts_must_be_integer_zero(self):
        for crit in (False, None, "0", 0.5, 1):
            with self.subTest(crit=crit):
                b = green()["bundle"]
                b["vulnerabilities"]["critical"] = crit
                self.assertTrue(check_bundle(b, HEAD))

    def test_release_bundle_requirements(self):
        base = green()["bundle"]
        self.assertEqual(check_bundle(base, HEAD), [])
        self.assertTrue(check_bundle(None, HEAD))
        mutations = {
            "wrong head": lambda b: b.update(head_sha=OTHER),
            "no images": lambda b: b.update(images={}),
            "tag not digest": lambda b: b.update(images={"api": "latest"}),
            "no sbom": lambda b: b.pop("sbom"),
            "high vuln": lambda b: b["vulnerabilities"].update(high=1),
            "no scanner": lambda b: b["vulnerabilities"].pop("scanner"),
            "review pending": lambda b: b["review"].update(status="pending"),
            "review other sha": lambda b: b["review"].update(head_sha=OTHER),
        }
        for name, mutate in mutations.items():
            with self.subTest(name):
                b = copy.deepcopy(base)
                mutate(b)
                self.assertTrue(check_bundle(b, HEAD))

    def test_missing_bundle_fails_the_gate(self):
        d = green()
        d["bundle"] = None
        self.assertFalse(gate(d)[0])
        self.assertTrue(gate(d, require_bundle=False)[0])

    def test_short_candidate_sha_is_rejected(self):
        self.assertFalse(gate(green(), head="abc123")[0])

    def test_index_checks_directly(self):
        self.assertTrue(check_evidence_index("o", None, None, HEAD))
        self.assertEqual(check_evidence_index("o", {"head_sha": HEAD, "run_attempt": 1}, run("x"), HEAD), [])


if __name__ == "__main__":
    unittest.main()
