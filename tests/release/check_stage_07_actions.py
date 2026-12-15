#!/usr/bin/env python3
"""Offline verifier for the original banking CI ZIP and trusted GitHub REST responses.

Use the Stage 06 directory layout, but place the banking ZIP in each archive.zip.
No network calls, extraction, deployment or permission changes.
"""
import argparse
import json
from pathlib import Path
import struct
import zipfile
import zlib

from check_stage_06_actions import ReleaseProfile, STAGE_06, verify_release as check_release

STATES = frozenset({
    "disabled", "empty", "consent", "mapping", "active", "queued", "inbox", "pending",
    "duplicate", "posted", "rules", "revoked",
})
JOURNEYS = frozenset({
    "disabled-import-fallback", "owner-synthetic-consent", "cancelled-consent", "explicit-account-mapping",
    "queued-worker-recovery", "pending-never-posts", "posted-explicit-approval", "duplicate-delivery",
    "ambiguous-overlap", "distinct-with-reason", "stale-review", "protected-correction",
    "missing-fx-coverage", "rule-preview-accept", "rule-conflict-reject", "viewer-foreign-scope",
    "revoke-reconnect", "mobile-keyboard", "switch-workspace", "provider-snapshot-private-exports",
})
BANK_STEPS = frozenset({"stack", "migrate", "storage", "browser", "banking", "evidence"})
CHECKS = dict(STAGE_06.critical_steps) | {
    "banking-browser": {"Build isolated synthetic banking stack", "Verify real private object storage",
                        "Exercise banking journeys in Chromium", "Bind banking screenshots to checkout"},
    "banking-migration": {"Populate exact Stage 06 and exercise Stage 07 migrations",
                          "Run bounded provider ingestion benchmark"},
}
STAGE_07 = ReleaseProfile("banking", "finora-banking-evidence", "banking-browser", "banking-ci-status.json",
                          STAGE_06.jobs | {"banking-browser", "banking-migration"}, BANK_STEPS, STATES, JOURNEYS, CHECKS)


def verify_release(directory, pr_sha, main_sha=None):
    return check_release(directory, pr_sha, main_sha, profile=STAGE_07)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--pr-sha", required=True)
    parser.add_argument("--main-sha")
    args = parser.parse_args()
    try:
        result = verify_release(args.directory, args.pr_sha, args.main_sha)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, zipfile.BadZipFile, zlib.error, struct.error) as exc:
        parser.exit(1, f"Stage 07 acceptance not verified: {exc}\n")
    print(json.dumps(result, indent=2))
