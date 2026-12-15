"""Verify exact Stage 10 hosted evidence; never infer launch readiness from CI."""
import argparse
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import stat
import struct
import zipfile
import zlib

from check_stage_06_actions import (git_record, inspect_run, need, page,
                                    png_dimensions, read_json, strict_json,
                                    verify_release as verify)
from check_stage_09_actions import STAGE_09

JOURNEYS = frozenset((
    "onboarding-import-export", "team-grant-revoke", "workspace-switch",
    "import-overlap-rollback", "fx-history", "financial-relationships",
    "bank-replay-revoke", "assistant-evidence", "billing-lifecycle",
    "worker-recovery", "restored-workspace", "disabled-degraded-mode",
))
WIDTHS = {390, 768, 1280, 1440}
CHECKS = {
    "restore": frozenset(("database", "private_objects", "key_versions", "wrong_key_denied",
                           "corrupt_backup_denied", "permissions", "expiry", "ledger_oracle")),
    "hardening": frozenset(("populated_upgrade", "financial_oracle", "tenant_permissions",
                              "worker_recovery", "bounded_workload", "dependency_scan",
                              "production_disabled", "privacy_retention")),
}
CRITICAL = dict(STAGE_09.critical_steps) | {
    "assistant-migration": set(STAGE_09.critical_steps["assistant-migration"]) | {
        "Preserve populated Stage 09 schema rows and guards on exact Stage 10 checkout",
    },
    "release-e2e": {"Run cross-feature release browser suite", "Publish release browser evidence"},
    "release-restore": {"Run isolated encrypted backup and restore drill", "Publish release restore evidence"},
    "release-hardening": {"Run release hardening checks", "Publish release hardening evidence"},
}
PROFILE = replace(STAGE_09, jobs=STAGE_09.jobs | CRITICAL.keys(), critical_steps=CRITICAL)
MAX_ZIP = 128 * 1024 * 1024


def _release_archive(directory, name, run, jobs, artifacts, pull, sha, event):
    path = directory / (name + ".zip")
    job = {"evidence": "release-e2e", "restore": "release-restore", "hardening": "release-hardening"}[name]
    art = inspect_run(run, jobs, artifacts, pull, sha, event,
                      profile=replace(PROFILE, artifact="finora-release-" + name, job=job))
    size = path.stat().st_size
    need(0 < size == art["size_in_bytes"] <= MAX_ZIP, "release ZIP size mismatch")
    with path.open("rb") as fp:
        digest = hashlib.file_digest(fp, "sha256").hexdigest()
    need("sha256:" + digest == art["digest"], "release ZIP digest mismatch")
    manifest = "stage10-" + ("release" if name == "evidence" else name) + ".json"
    tree, _ = git_record(read_json(directory / "head.json"), sha)
    with zipfile.ZipFile(path) as z:
        members = z.infolist()
        filenames = {m.filename for m in members}
        need(len(filenames) == len(members) and manifest in filenames, "invalid archive inventory")
        need(sum(m.file_size for m in members) <= MAX_ZIP, "oversize archive contents")
        for m in members:
            need("/" not in m.filename and "\\" not in m.filename
                 and stat.S_IFMT(m.external_attr >> 16) in (0, stat.S_IFREG)
                 and not m.flag_bits & 1 and m.compress_type in (0, 8)
                 and 0 < m.file_size <= 8 * 1024 * 1024, "unsafe release archive member")
        m = strict_json(z.read(manifest))
        for field, expected in {"head_sha": sha, "tested_checkout_sha": sha, "tree_sha": tree,
                                "event": event, "run_id": run["id"],
                                "attempt": run["run_attempt"]}.items():
            need(type(m[field]) is type(expected) and m[field] == expected,
                 f"{name} manifest {field} mismatch")
        if name == "evidence":
            _browser_completion(m)
            _screens(z, m["screenshots"], filenames - {manifest})
        else:
            need(filenames == {manifest}, "unexpected auxiliary evidence contents")
            need(m["checks"] == dict.fromkeys(CHECKS[name], "success"),
                 f"{name} missing mandatory gates")
            if name == "restore":
                measurements = m["measurements"]
                for key in ("backup_seconds", "restore_seconds", "verification_seconds",
                            "backup_bytes", "restored_rows", "restored_objects",
                            "restored_key_versions", "recovered_watermark_unix"):
                    v = measurements[key]
                    need(type(v) in (int, float) and math.isfinite(v) and v > 0,
                         f"missing positive restore measurement: {key}")
                v = measurements["lost_interval_seconds"]
                need(type(v) in (int, float) and math.isfinite(v) and v >= 0,
                     "missing recovery interval")
            else:
                for key in ("unresolved_critical", "unresolved_high"):
                    need(type(m[key]) is int and m[key] == 0, f"unresolved security gate: {key}")
                need(type(m["focused_tests"]) is int and m["focused_tests"] > 0,
                     "no focused hardening test count")
    return {"id": art["id"], "sha256": digest, "bytes": size}


def _browser_completion(manifest):
    need(manifest["status"] == "passed", "browser checkpoint is not acceptance evidence")
    need(len(manifest["journeys"]) == len(JOURNEYS) and set(manifest["journeys"]) == JOURNEYS
         and manifest["journey_results"] == dict.fromkeys(JOURNEYS, "passed"),
         "missing or unexpected completed cross-feature journeys")
    need(manifest["accessibility"] == "success", "accessibility checks not successful")
    for key in ("report-evidence-keyboard-390", "report-evidence-keyboard-1440"):
        need(manifest["accessibility_checks"].get(key) == "passed", "missing responsive keyboard check")
    rows = manifest["screenshots"]
    need(manifest["responsive_checks"] == {
        f'{r["state"]}-{r["width"]}': "passed" for r in rows
    }, "responsive results do not match the captured inventory")
    need(all(r.get("assertion", "").startswith("settled ") for r in rows),
         "a route-heading snapshot does not prove settled, responsive content")


def _screens(z, rows, filenames):
    need(len(rows) == len(filenames) and {r["file"] for r in rows} == filenames,
         "missing or duplicate screenshot inventory")
    pairs, hashes = set(), set()
    for r in rows:
        state, width = r["state"], r["width"]
        need(state and isinstance(state, str) and width in WIDTHS and r["journey"] in JOURNEYS
             and r["context"].strip() and r["file"] == f"release-{state}-{width}.png",
             "invalid screenshot identity")
        data = z.read(r["file"])
        digest = hashlib.sha256(data).hexdigest()
        need(png_dimensions(data) == (width, r["height"])
             and (r["bytes"], r["sha256"]) == (len(data), digest), "wrong screenshot metadata")
        need(digest not in hashes and (state, width) not in pairs, "duplicate screenshot")
        pairs.add((state, width))
        hashes.add(digest)
    states = {s for s, _ in pairs}
    need(len(states) >= 24 and pairs == {(s, w) for s in states for w in WIDTHS},
         "incomplete release-wide responsive matrix")


def verify_release(directory, pr_sha, main_sha=None):
    result = verify(directory, pr_sha, main_sha, profile=PROFILE)
    pull = read_json(directory / "pull.json")
    for kind, info in result.items():
        need(info["head_sha"] == info["tested_checkout_sha"], "not the exact candidate")
        local = directory / kind
        run, jobs, artifacts = (read_json(local / (n + ".json"))
                                for n in ("run", "jobs", "artifacts"))
        info["stage10"] = {name: _release_archive(local, name, run, jobs, artifacts, pull,
                                                 info["head_sha"], info["event"])
                           for name in ("evidence", "restore", "hardening")}
    if main_sha:
        for name in result["pr"]["stage10"]:
            need(result["pr"]["stage10"][name]["id"] != result["main"]["stage10"][name]["id"],
                 "reused PR artifact for main")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--pr-sha", required=True)
    parser.add_argument("--main-sha")
    args = parser.parse_args()
    try:
        result = verify_release(args.directory, args.pr_sha, args.main_sha)
    except (OSError, KeyError, TypeError, ValueError, AttributeError, RuntimeError,
            zipfile.BadZipFile, zlib.error, struct.error) as exc:
        parser.exit(1, f"Stage 10 hosted acceptance not verified: {exc}\n")
    print(json.dumps(result, indent=2))
