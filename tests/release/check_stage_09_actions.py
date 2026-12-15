"""Independently verify Stage 09 original Actions archives on the exact PR and main."""
import argparse
import json
from pathlib import Path
import struct
import zipfile
import zlib

from check_stage_06_actions import ReleaseProfile, verify_release as verify
from check_stage_08_actions import STAGE_08

STATES = frozenset({
    "owner", "owner-pending", "owner-active", "owner-cancel", "owner-downgrade",
    "owner-restricted", "owner-recovered",
})
JOURNEYS = frozenset({
    "legacy-owner", "exact-catalog", "forged-amount", "anonymous-denied",
    "tenant-denied", "viewer-read-only", "revocation", "editor-denied",
    "no-card-trial", "abandon-quote", "password-rejected", "pending-checkout",
    "verified-invoice", "cancel-at-boundary", "reopen-renewal", "scheduled-downgrade",
    "stale-quote", "idempotent-replay", "signed-failure", "foreign-checkout",
    "seat-quota", "account-quota", "trial-expiry", "expired-history", "synthetic-recovery",
})
STEPS = frozenset({"stack","storage","browser","billing","evidence"})
CRITICAL = dict(STAGE_08.critical_steps) | {
    "assistant-migration": set(STAGE_08.critical_steps["assistant-migration"]) | {
        "Preserve populated Stage 08 historical rows and guards on exact Stage 09 checkout",
    },
    "billing-migration": {
        "Preserve populated Stage 08 organization and subscription through Stage 09 upgrade",
        "Exercise billing quota races and provider lifecycle on PostgreSQL",
        "Test durable billing worker process recovery",
        "Verify Stage 09 exact-checkout proof self-tests",
        "Verify 20000 billing deliveries and quota events on PostgreSQL",
        "Bind full billing workload to checkout",
        "Publish hosted billing workload measurements",
    },
    "billing-browser": {
        "Start isolated PostgreSQL Redis Celery and private MinIO",
        "Migrate and verify private MinIO roundtrip and unsigned denial",
        "Install pinned real Chromium", "Exercise synthetic billing UI",
        "Bind billing screenshots to checkout",
    },
}
STAGE_09 = ReleaseProfile(
    "billing", "finora-billing-evidence", "billing-browser", "billing-ci-status.json",
    STAGE_08.jobs | {"billing-migration", "billing-browser"}, STEPS, STATES, JOURNEYS, CRITICAL,
)


def verify_release(directory, pr_sha, main_sha=None):
    result = verify(directory, pr_sha, main_sha, profile=STAGE_09)
    if result["pr"]["tested_checkout_sha"] != pr_sha:
        raise ValueError("Stage 09 requires exact feature HEAD checkout")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--pr-sha", required=True)
    parser.add_argument("--main-sha")
    args = parser.parse_args()
    try:
        result = verify_release(args.directory, args.pr_sha, args.main_sha)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, zipfile.BadZipFile, zlib.error, struct.error) as exc:
        parser.exit(1, f"Stage 09 acceptance not verified: {exc}\n")
    print(json.dumps(result, indent=2))
