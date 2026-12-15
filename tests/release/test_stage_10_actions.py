"""Fail closed when new release evidence is absent or incomplete."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import check_stage_10_actions as s10
from check_stage_09_actions import STAGE_09


class StageTenChecks(unittest.TestCase):
    def test_prior_accepted_job_inventory_is_unchanged(self):
        self.assertEqual(len(STAGE_09.jobs), 19)
        self.assertEqual(s10.PROFILE.jobs - STAGE_09.jobs,
                         {"release-e2e", "release-restore", "release-hardening"})
        for k, steps in STAGE_09.critical_steps.items():
            self.assertLessEqual(steps, s10.PROFILE.critical_steps[k])

    def test_rejects_missing_responsive_inventory(self):
        with self.assertRaisesRegex(ValueError, "responsive matrix"):
            s10._screens(None, [], set())

    def test_rejects_baseline_claim_without_release_artifacts(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with patch.object(s10, "verify", return_value={"pr": {
                "head_sha": "a", "tested_checkout_sha": "a", "event": "pull_request",
            }}):
                with self.assertRaises(FileNotFoundError):
                    s10.verify_release(root, "a")

    def test_rejects_pr_candidate_substitution(self):
        with patch.object(s10, "read_json", return_value={}), patch.object(
            s10, "verify", return_value={"pr": {"head_sha": "a", "tested_checkout_sha": "b"}},
        ):
            with self.assertRaisesRegex(ValueError, "exact candidate"):
                s10.verify_release(Path("/unused"), "a")


if __name__ == "__main__":
    unittest.main()
