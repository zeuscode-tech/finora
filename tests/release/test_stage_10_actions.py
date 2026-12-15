"""Fail closed when new release evidence is absent or incomplete."""
import hashlib
import json
import struct
import zlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import check_stage_10_actions as s10
import check_stage_10_screenshot_checkpoint as checkpoint
from check_stage_09_actions import STAGE_09


class StageTenChecks(unittest.TestCase):
    def test_prior_accepted_job_inventory_is_unchanged(self):
        self.assertEqual(len(STAGE_09.jobs), 19)
        self.assertEqual(s10.PROFILE.jobs - STAGE_09.jobs,
                         {"release-e2e", "release-restore", "release-hardening"})
        for k, steps in STAGE_09.critical_steps.items():
            self.assertLessEqual(steps, s10.PROFILE.critical_steps[k])

    def test_green_looking_checkpoint_is_not_browser_acceptance(self):
        journeys = list(s10.JOURNEYS)
        record = {"status": "incomplete", "journeys": journeys,
                  "journey_results": dict.fromkeys(journeys, "passed"), "accessibility": "success",
                  "accessibility_checks": {"report-evidence-keyboard-390": "passed",
                                           "report-evidence-keyboard-1440": "passed"},
                  "responsive_checks": {"dashboard-390": "passed"},
                  "screenshots": [{"state": "dashboard", "width": 390,
                                   "assertion": "route heading and no page overflow"}]}
        with self.assertRaisesRegex(ValueError, "checkpoint"):
            s10._browser_completion(record)
        record["status"] = "passed"
        with self.assertRaisesRegex(ValueError, "settled"):
            s10._browser_completion(record)
        record["screenshots"][0]["assertion"] = "settled dashboard content"
        s10._browser_completion(record)
        record["journey_results"]["restored-workspace"] = "partial"
        with self.assertRaisesRegex(ValueError, "journeys"):
            s10._browser_completion(record)

    def test_rejects_missing_responsive_inventory(self):
        with self.assertRaisesRegex(ValueError, "responsive matrix"):
            s10._screens(None, [], set())

    def test_screenshot_checkpoint_is_not_release_evidence(self):
        def chunk(tag, body):
            return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))

        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            manifest = {"status": "incomplete", "head_sha": "head", "tested_checkout_sha": "head",
                        "tree_sha": "tree", "event": "pull_request", "run_id": 1, "attempt": 2,
                        "screenshots": []}
            file = path / "stage10-release.json"
            for state_id in range(24):
                state = f"view-{state_id}"
                for width in sorted(s10.WIDTHS):
                    name = f"release-{state}-{width}.png"
                    raster = (bytes([0]) + bytes([state_id, 0, 0]) * width) * 320
                    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB",
                            width, 320, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raster))
                            + chunk(b"IEND", b""))
                    (path / name).write_bytes(data)
                    manifest["screenshots"].append({
                        "state": state, "width": width, "height": 320, "file": name,
                        "context": "authenticated-synthetic-local", "journey": "workspace-switch",
                        "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data),
                    })
            env = {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_RUN_ID": "1", "GITHUB_RUN_ATTEMPT": "2"}
            with patch.dict(checkpoint.os.environ, env), patch.object(
                checkpoint.subprocess, "check_output", side_effect=lambda args, text: (
                    "tree" if args[-1] == "HEAD^{tree}" else "head"
                ),
            ):
                file.write_text(json.dumps(manifest))
                self.assertEqual(checkpoint.verify_local(path), 96)
                manifest["attempt"] = 1
                file.write_text(json.dumps(manifest))
                with self.assertRaisesRegex(ValueError, "not bound"):
                    checkpoint.verify_local(path)
                manifest["attempt"] = 2
                file.write_text(json.dumps(manifest))
                (path / manifest["screenshots"][0]["file"]).unlink()
                with self.assertRaisesRegex(ValueError, "inventory"):
                    checkpoint.verify_local(path)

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
