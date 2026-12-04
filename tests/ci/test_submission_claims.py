"""Submission text must not claim more than the evaluation and activation evidence supports (B3-09, F-04)."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
FILES = ("README.md", "docs/submission/PROJECT_DESCRIPTION.md", "docs/submission/VIDEO_SCRIPT.md",
         "docs/submission/DEMO_WALKTHROUGH.md", "docs/submission/KNOWN_LIMITATIONS.md")
OVERSTATEMENTS = ("met the declared thresholds", "evaluation that met", "activation is created", "evaluation passed")


class SubmissionClaims(unittest.TestCase):
    def read(self, rel):
        return (ROOT / rel).read_text(encoding="utf-8")

    def test_no_file_claims_a_met_threshold_or_a_created_activation(self):
        for rel in FILES:
            text = self.read(rel).lower()
            for phrase in OVERSTATEMENTS:
                self.assertNotIn(phrase, text, f"{rel}: {phrase}")

    def test_the_limitations_state_the_inconclusive_verdict_and_the_missing_review(self):
        text = self.read("docs/submission/KNOWN_LIMITATIONS.md")
        self.assertRegex(text, r"INCONCLUSIVE")
        self.assertRegex(text, r"NO_INDEPENDENT_REVIEWER")
        self.assertRegex(text, r"no live model call")

    def test_the_project_description_carries_the_no_model_call_and_no_activation_sentence(self):
        text = re.sub(r"\s+", " ", self.read("docs/submission/PROJECT_DESCRIPTION.md"))
        self.assertIn("makes no live model call", text)
        self.assertIn("INCONCLUSIVE", text)

    def test_footprint_figures_match_the_resource_measurements(self):
        """N-05: one footprint figure, the one RESOURCE_MEASUREMENTS.md attributes to a CI run, everywhere."""
        source = self.read("docs/operations/RESOURCE_MEASUREMENTS.md")
        self.assertIn("| **Sum of peaks** | | | 637.0 | 635.8 | 655.7 | | 3776 |", source)
        self.assertNotIn("is not configurable today", source)
        self.assertIn("RELAYFORGE_WORKER_MAX_CONCURRENT_ACTIVITIES", source)
        for rel in ("README.md", "docs/submission/PROJECT_DESCRIPTION.md"):
            text = self.read(rel)
            self.assertIn("635.8 to 637.0 MiB", text, rel)
            self.assertIn("47345552151", text, rel)
            self.assertNotIn("604 MiB", text, rel)
            self.assertNotIn("4288 MiB", text, rel)
        self.assertIn("3776 MiB", self.read("README.md"))

    def test_the_walkthrough_marker_points_at_nothing_that_no_longer_exists(self):
        text = self.read("docs/submission/DEMO_WALKTHROUGH.md")
        self.assertNotIn("in this build ([KNOWN_LIMITATIONS.md]", text)


if __name__ == "__main__":
    unittest.main()
