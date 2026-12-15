"""Bind original Stage 08 Actions screenshot bytes to a reviewed tree and independent PR/push CI."""
import argparse
import json
from pathlib import Path
import struct
import zipfile
import zlib

from check_stage_06_actions import ReleaseProfile, verify_release as check
from check_stage_07_actions import STAGE_07

STATES = frozenset({
    "empty", "complete", "foreign", "variance", "comparison", "obligations", "rules",
    "clarification", "queued", "fallback", "expired", "denied", "history",
})
JOURNEYS = frozenset({
    "no-accounts", "canonical-operating", "native-currencies", "missing-fx", "variance-source-gap",
    "period-comparison", "overdue-commitments", "rule-explanation", "ambiguous-follow-up",
    "read-only-action", "captured-versus-current", "expired-source", "cancel-and-recover",
    "provider-fallback", "quota-or-disabled", "private-owner-denial", "revoke-queued-actor",
    "delete-private-history", "workspace-switch", "keyboard-mobile-citations",
})
STEPS = frozenset({"stack", "migrate", "storage", "browser", "assistant", "evidence"})
CRITICAL = dict(STAGE_07.critical_steps) | {
    "assistant-browser": {"Start Stage 08 isolated real stack", "Migrate and seed safe assistant fixtures",
                          "Require private encrypted MinIO roundtrips and unsigned denial",
                          "Exercise evidence-grounded assistant in real Chromium", "Bind assistant screenshots to checkout"},
    "assistant-migration": {"Verify Stage 08 release proof self-tests", "Score frozen assistant corpus",
                            "Upgrade populated exact Stage 07 and guard downgrade",
                            "Measure assistant over 20000 postings and concurrent tenants"},
}
STAGE_08 = ReleaseProfile("assistant", "finora-assistant-evidence", "assistant-browser", "assistant-ci-status.json",
                          STAGE_07.jobs | {"assistant-browser", "assistant-migration"}, STEPS, STATES, JOURNEYS, CRITICAL)


def verify_release(directory, pr_sha, main_sha=None):
    result = check(directory, pr_sha, main_sha, profile=STAGE_08)
    if result["pr"]["tested_checkout_sha"] != pr_sha:
        raise ValueError("Stage 08 requires exact feature HEAD checkout; a synthetic merge is insufficient")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--pr-sha", required=True)
    p.add_argument("--main-sha")
    a = p.parse_args()
    try:
        evidence = verify_release(a.directory, a.pr_sha, a.main_sha)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, zipfile.BadZipFile, zlib.error, struct.error) as e:
        p.exit(1, f"Stage 08 acceptance not verified: {e}\n")
    print(json.dumps(evidence, indent=2))
