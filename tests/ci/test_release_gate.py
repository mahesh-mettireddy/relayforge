"""RF-A01: no failed, skipped, missing, cancelled or blocked mandatory stage yields a successful release."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts" / "ci"))
from release_gate import Policy, classify, deferral_ok, evaluate, parse_deferrals  # noqa: E402

POLICY = Policy({
    "ci-fast/docs": {"mandatory": True, "deferrable": False},
    "ci-security/security-suite": {"mandatory": True, "deferrable": False},
    "ci-eval/live-evals": {"mandatory": True, "deferrable": False},
    "ci-browser/optional-menu": {"mandatory": False, "deferrable": True},
})
GREEN = {
    "ci-fast": {"docs": "success"},
    "ci-security": {"security-suite": "success"},
    "ci-eval": {"live-evals": "success"},
    "ci-browser": {"optional-menu": "success"},
}


def with_job(wf, job, conclusion):
    jobs = {k: dict(v) for k, v in GREEN.items()}
    jobs[wf][job] = conclusion
    return jobs


class Gate(unittest.TestCase):
    def test_all_green_passes(self):
        self.assertTrue(evaluate(GREEN, POLICY, [], "v1")[0])

    def test_bad_conclusions_on_mandatory_stage_fail_the_release(self):
        bad = ("failure", "skipped", "cancelled", "timed_out", "action_required", None, "missing", "neutral", "weird")
        for c in bad:
            with self.subTest(conclusion=c):
                self.assertFalse(evaluate(with_job("ci-security", "security-suite", c), POLICY, [], "v1")[0])

    def test_missing_workflow_fails(self):
        jobs = {k: v for k, v in GREEN.items() if k != "ci-security"}
        self.assertFalse(evaluate(jobs, POLICY, [], "v1")[0])

    def test_blocked_credentials_do_not_pass(self):
        jobs = with_job("ci-eval", "live-evals", "skipped")
        jobs["ci-eval"]["blocked-no-credentials"] = "success"
        ok, table = evaluate(jobs, POLICY, [], "v1")
        self.assertFalse(ok)
        self.assertIn(("ci-eval/live-evals", "BLOCKED"), table)

    def test_csv_cannot_defer_a_mandatory_stage(self):
        csvtext = ("workflow,job,approval,owner,scope,release_version\n"
                   "ci-security,security-suite,OWNER-1,mahesh,ci-security/security-suite,v1\n")
        jobs = with_job("ci-security", "security-suite", "failure")
        self.assertFalse(evaluate(jobs, POLICY, parse_deferrals(csvtext), "v1")[0])

    def test_optional_stage_can_be_deferred_only_with_complete_matching_entry(self):
        jobs = with_job("ci-browser", "optional-menu", "skipped")
        good = ("workflow,job,approval,owner,scope,release_version\n"
                "ci-browser,optional-menu,OWNER-2,mahesh,ci-browser/optional-menu,v1\n")
        self.assertTrue(evaluate(jobs, POLICY, parse_deferrals(good), "v1")[0])
        for bad in (
            good.replace("OWNER-2", ""),                       # no approval
            good.replace("mahesh", ""),                        # no owner
            good.replace("optional-menu,v1", "optional-menu,v0"),  # other release
            good.replace("ci-browser/optional-menu,v1", "other,v1"),  # other scope
        ):
            with self.subTest(bad=bad):
                self.assertFalse(evaluate(jobs, POLICY, parse_deferrals(bad), "v1")[0])
        self.assertFalse(evaluate(jobs, POLICY, parse_deferrals(good), "v2")[0])

    def test_policy_rejects_mandatory_and_deferrable(self):
        with self.assertRaises(ValueError):
            Policy.load('{"stages": {"a/b": {"mandatory": true, "deferrable": true}}}')

    def test_classify(self):
        self.assertEqual(classify("success", False), "VERIFIED")
        self.assertEqual(classify("skipped", False), "NOT_STARTED")
        self.assertEqual(classify("cancelled", False), "FAILED")
        self.assertEqual(classify("skipped", True), "BLOCKED")
        self.assertIsNone(deferral_ok("ci-fast/docs", [], POLICY, "v1"))


if __name__ == "__main__":
    unittest.main()
