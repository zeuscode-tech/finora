#!/usr/bin/env python3
"""Validate locally downloaded Stage 06 Actions evidence. Does not log in or mutate anything.

Collect the specified GitHub REST JSON and original Actions ZIP over a trusted channel
(see docs/61_Stage_06_Test_Report.md). This binds bytes to a reviewed commit; it does
not establish that a screenshot is beautiful, an oracle is right, or a service is safe.
"""
import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import stat
import struct
import zipfile
import zlib

REPO = "zeuscode-tech/finora"
WORKFLOW = ".github/workflows/foundation.yml"
ARTIFACT = "finora-reporting-evidence"
STATUS_FILE = "reporting-ci-status.json"
WIDTHS = {390, 768, 1280, 1440}
STATES = {
    "empty", "dashboard", "incomplete", "variance", "cash-chart", "cash-table",
    "drilldown", "operating", "foreign", "obligations", "queue", "ready", "expired",
    "denied", "mobile-filters",
}
JOURNEYS = {
    "empty-workspace", "reviewed-dashboard", "incomplete-known-only", "variance-and-stale",
    "cash-scope-filters", "chart-table-paged-evidence", "operating-refunds-comparison",
    "foreign-resolution-pinned-history", "obligation-aging", "viewer-permissions",
    "csv-reviewed-download", "pdf-reviewed-download", "stale-export-review",
    "worker-recovery-expiry", "two-workspace-switch", "revoked-requester", "mobile-keyboard",
    "no-applicable-retry",
}
JOBS = {
    "backend", "frontend", "security", "compose-smoke", "transaction-browser", "financial-browser",
    "relationship-browser", "fx-browser", "import-browser", "obligation-browser",
    "reconciliation-browser", "reporting-browser", "reporting-migration",
}
STEPS = {"stack", "migrate", "storage", "browser", "reporting", "evidence"}
# Fail closed on a deleted or renamed mandatory release step. Add names after
# reviewing intentional workflow changes; a green empty job is not evidence.
CRITICAL_STEPS = {
    "backend": {"Reproduce 20k reconciliation and every evidence page in a fresh database",
                "Measure 20k reporting, snapshot capture, full evidence and render"},
    "reporting-browser": {"Build the isolated production UI and genuine service stack",
                          "Migrate and seed only synthetic evidence",
                          "Require encrypted statement and report roundtrips plus unsigned denial",
                          "Install pinned Chromium runner and local PDF verifier",
                          "Verify real Stage 06 reports and exports in Chromium",
                          "Check named journeys and four-width matrix against the exact checkout"},
    "reporting-migration": {"Build exact populated 05.7 fixture, then migrate Stage 06"},
}
# Only known runner-generated post-action housekeeping may be conditionally
# skipped. Never apply this exemption to tests, setup, artifacts, or teardown.
POST_HOUSEKEEPING = {
    "Post Run actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683",
    "Post Run actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020",
    "Post Run actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065",
}
MAX_ARCHIVE = 384 * 1024**2
MAX_PNG = 16 * 1024**2
MAX_RASTER = 96 * 1024**2
MAX_META = 2 * 1024**2


@dataclass(frozen=True)
class ReleaseProfile:
    prefix: str
    artifact: str
    job: str
    status_file: str
    jobs: frozenset
    steps: frozenset
    states: frozenset
    journeys: frozenset
    critical_steps: dict


STAGE_06 = ReleaseProfile("reporting", ARTIFACT, "reporting-browser", STATUS_FILE, frozenset(JOBS),
                          frozenset(STEPS), frozenset(STATES), frozenset(JOURNEYS), CRITICAL_STEPS)


def need(ok, message):
    if not ok:
        raise ValueError(message)


def commit_id(value):
    need(isinstance(value, str) and re.fullmatch("[0-9a-f]{40}", value), "expected full Git SHA")
    return value


def positive(value):
    return type(value) is int and value > 0


def strict_json(raw):
    def pairs(items):
        obj = dict(items)
        need(len(obj) == len(items), "duplicate JSON key")
        return obj

    need(len(raw) <= MAX_META, "oversize JSON metadata")
    return json.loads(raw, object_pairs_hook=pairs)


def read_json(path):
    need(path.stat().st_size <= MAX_META, "oversize JSON file")
    return strict_json(path.read_bytes())


def git_record(record, expected):
    need(record["sha"] == commit_id(expected), "commit object identity mismatch")
    return commit_id(record["tree"]["sha"]), [commit_id(x["sha"]) for x in record["parents"]]


def check_pull(pull, expected_head, expected_main=None):
    need(positive(pull["number"]), "missing PR number")
    need(pull["head"]["repo"]["full_name"] == pull["base"]["repo"]["full_name"] == REPO,
         "expected same-repository pull request")
    need(pull["base"]["ref"] == "main" and pull["head"]["ref"] != "main", "wrong PR branches")
    need(pull["head"]["sha"] == commit_id(expected_head), "PR head is not the intended revision")
    if expected_main:
        need(pull["merged"] is True and pull["state"] == "closed", "PR not merged")
        need(pull["merge_commit_sha"] == commit_id(expected_main) != expected_head,
             "PR merge does not identify distinct expected main")


def page(data, name):
    rows = data[name]
    need(isinstance(rows, list) and type(data["total_count"]) is int
         and data["total_count"] == len(rows), "truncated or invalid " + name + " page")
    return rows


def inspect_run(run, jobs, artifacts, pull, sha, event, *, profile=STAGE_06):
    need(run["repository"]["full_name"] == REPO and run["head_sha"] == commit_id(sha), "wrong run source")
    need(run["path"] in {WORKFLOW, WORKFLOW + "@refs/heads/main"} and run["event"] == event,
         "wrong workflow or event")
    need(run["head_branch"] == ("main" if event == "push" else pull["head"]["ref"]),
         "run branch does not match requested release")
    # Historical REST responses can return an empty PR list even for merged same-repo
    # PR runs. In that case the feature head, branch, test-merge parent, reviewed tree
    # and actual release merge provide the remaining provenance checks.
    if event == "pull_request" and run.get("pull_requests"):
        need(any(p["number"] == pull["number"] and p["head"]["sha"] == sha
                 and p["base"]["ref"] == "main" for p in run["pull_requests"]),
             "workflow is associated with a different pull request")
    need((run["status"], run["conclusion"]) == ("completed", "success"), "run not successful")
    rid, attempt = run["id"], run["run_attempt"]
    need(positive(rid) and positive(attempt), "invalid Actions run or attempt")
    rows = page(jobs, "jobs")
    need(len(rows) == len(profile.jobs) and {j["name"] for j in rows} == profile.jobs, "wrong set of named CI jobs")
    need(len({j["id"] for j in rows}) == len(profile.jobs), "duplicate job ID")
    for j in rows:
        need(positive(j["id"]) and (j["run_id"], j["run_attempt"], j["head_sha"]) == (rid, attempt, sha),
             "job identity or attempt mismatch: " + j["name"])
        need((j["status"], j["conclusion"]) == ("completed", "success"), "job not successful: " + j["name"])
        # Success-only workflow jobs must contain actual non-runner work. The reviewer
        # must still inspect step logs (e.g. benchmark samples, counts, MinIO 403).
        steps = j["steps"]
        need(isinstance(steps, list) and any(
            s["status"] == "completed" and s["conclusion"] == "success"
            and s["name"] not in {"Set up job", "Complete job"}
            and not s["name"].startswith("Post ") for s in steps), "job has no executed steps")
        need(all(s["status"] == "completed" and (s["conclusion"] == "success" or
                 (s["conclusion"] == "skipped" and s["name"] in POST_HOUSEKEEPING)) for s in steps),
             "required CI job contains unexecuted, skipped or unsuccessful step: " + j["name"])
        need(profile.critical_steps.get(j["name"], set()) <= {s["name"] for s in steps},
             "missing named release step in " + j["name"])
    arts = [a for a in page(artifacts, "artifacts") if a["name"] == profile.artifact]
    need(len(arts) == 1, "missing or ambiguous stage artifact")
    art = arts[0]
    need(positive(art["id"]) and art["expired"] is False, "artifact expired or lacks identity")
    source = art["workflow_run"]
    need((source["id"], source["head_sha"], source["head_branch"]) == (rid, sha, run["head_branch"]),
         "artifact identity mismatch")
    need(source["repository_id"] == source["head_repository_id"] == pull["base"]["repo"]["id"],
         "artifact from a different repository")
    return art


def png_dimensions(data):
    need(data.startswith(b"\x89PNG\r\n\x1a\n"), "invalid PNG signature")
    pos, width, height, channels, pieces, ended = 8, None, None, None, [], False
    while pos < len(data):
        need(pos + 12 <= len(data), "incomplete PNG chunk")
        size, tag = struct.unpack_from(">I4s", data, pos)
        end = pos + 12 + size
        need(end <= len(data), "PNG chunk exceeds file")
        body = memoryview(data)[pos + 8:end - 4]
        need(zlib.crc32(body, zlib.crc32(tag)) == struct.unpack_from(">I", data, end - 4)[0],
             "PNG chunk checksum mismatch")
        if width is None:
            need(tag == b"IHDR" and size == 13, "missing leading PNG image header")
            width, height, depth, color, comp, filt, interlace = struct.unpack(">IIBBBBB", body)
            # Chromium screenshots, not arbitrary PNG imports. For deliberate format
            # changes, update this independent verifier and retain corresponding tests.
            need(width in WIDTHS and 320 <= height <= 24000, "unexpected screenshot dimensions")
            need(depth == 8 and color in (2, 6) and (comp, filt, interlace) == (0, 0, 0),
                 "unexpected Chromium screenshot encoding")
            channels = {2: 3, 6: 4}[color]
        elif tag == b"IHDR":
            raise ValueError("duplicate PNG image header")
        elif tag == b"IDAT":
            pieces.append(body)
        elif tag == b"IEND":
            need(size == 0 and end == len(data) and pieces, "invalid PNG terminator")
            ended = True
        else:
            # Do not publish embedded textual/EXIF metadata or arbitrary payload chunks.
            need((tag == b"sRGB" and size == 1) or (tag == b"gAMA" and size == 4)
                 or (tag == b"pHYs" and size == 9) or (tag == b"cHRM" and size == 32),
                 "unexpected PNG metadata or unsupported chunk")
        pos = end
    need(ended, "missing PNG terminator")
    stride = 1 + width * channels
    size = height * stride
    need(size <= MAX_RASTER, "oversize screenshot raster")
    decoder = zlib.decompressobj()
    raster = decoder.decompress(b"".join(pieces), size + 1)
    need(len(raster) == size and decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail,
         "invalid or oversized compressed PNG raster")
    need(all(raster[i] <= 4 for i in range(0, size, stride)), "invalid PNG row filter")
    return width, height


def check_archive(path, art, run, head_git, tested_git, *, profile=STAGE_06):
    need(0 < path.stat().st_size == art["size_in_bytes"] <= MAX_ARCHIVE, "archive size mismatch")
    with path.open("rb") as fp:
        digest = hashlib.file_digest(fp, "sha256").hexdigest()
    need(art["digest"] == "sha256:" + digest, "archive differs from GitHub's published digest")
    expected = {f"{profile.prefix}-{s}-{w}.png": (s, w) for s in profile.states for w in WIDTHS}
    head_sha = run["head_sha"]
    head_tree, _ = git_record(head_git, head_sha)
    with zipfile.ZipFile(path) as z:
        entries = z.infolist()
        names = [i.filename for i in entries]
        need(len(names) == len(set(names)) and set(names) == set(expected) | {profile.status_file},
             "missing, duplicate, extra, nested or diagnostic artifact member")
        need(sum(i.file_size for i in entries) <= MAX_ARCHIVE, "oversize artifact contents")
        for i in entries:
            kind = stat.S_IFMT(i.external_attr >> 16)
            need(kind in (0, stat.S_IFREG) and not i.flag_bits & 1
                 and i.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                 and (0 < i.file_size <= MAX_META if i.filename == profile.status_file else 1024 <= i.file_size <= MAX_PNG),
                 "invalid artifact member type or size")
        m = strict_json(z.read(profile.status_file))
        need(isinstance(m, dict) and set(m) == {"job", "event", "tested_checkout_sha", "head_sha",
             "tree_sha", "run_id", "attempt", "steps", "journeys", "screenshots"},
             "unexpected or missing public manifest fields")
        tested = commit_id(m["tested_checkout_sha"])
        tree, parents = git_record(tested_git, tested)
        need(m["job"] == profile.job and m["event"] == run["event"] and m["head_sha"] == head_sha
             and m["tree_sha"] == tree == head_tree, "manifest source or tested tree mismatch")
        need(str(run["id"]) == str(m["run_id"]) and str(run["run_attempt"]) == str(m["attempt"]),
             "manifest run or attempt mismatch")
        if run["event"] == "push":
            need(tested == head_sha, "main checkout did not test the pushed SHA")
        else:
            need(tested == head_sha or (len(parents) == 2 and parents[1] == head_sha),
                 "PR checkout is not the feature head or its GitHub test merge")
        need(m["steps"] == dict.fromkeys(profile.steps, "success"), "not all release evidence steps passed")
        journeys = m["journeys"]
        need(isinstance(journeys, list) and len(journeys) == len(profile.journeys)
             and set(journeys) == profile.journeys, "incomplete or duplicated named journeys")
        rows = m["screenshots"]
        need(isinstance(rows, list) and len(rows) == len(expected)
             and {r["file"] for r in rows} == set(expected), "incorrect screenshot matrix")
        seen = set()
        for row in rows:
            need(set(row) == {"file", "state", "width", "height", "bytes", "sha256"},
                 "unexpected or missing public screenshot fields")
            filename = row["file"]
            state, width = expected[filename]
            data = z.read(filename)
            w, h = png_dimensions(data)
            sha = hashlib.sha256(data).hexdigest()
            need((w, h) == (width, row["height"])
                 and (row["state"], row["width"], row["bytes"], row["sha256"]) == (state, width, len(data), sha),
                 "screenshot contents or identity mismatch: " + filename)
            need(sha not in seen, "duplicate image bytes for distinct states or widths")
            seen.add(sha)
    return dict(run_id=run["id"], attempt=run["run_attempt"], event=run["event"], head_sha=head_sha,
                tested_checkout_sha=tested, tree_sha=tree, artifact_id=art["id"], artifact_sha256=digest,
                jobs=len(profile.jobs), journeys=len(profile.journeys), screenshots=len(expected))


def check_run(directory, pull, sha, event, *, profile=STAGE_06):
    run, jobs, artifacts, head, tested = [read_json(directory / (n + ".json"))
                                         for n in ("run", "jobs", "artifacts", "head", "checkout")]
    art = inspect_run(run, jobs, artifacts, pull, sha, event, profile=profile)
    result = check_archive(directory / "archive.zip", art, run, head, tested, profile=profile)
    result["permitted_skipped_housekeeping"] = [
        {"job": j["name"], "step": s["name"]} for j in jobs["jobs"] for s in j["steps"]
        if s["conclusion"] == "skipped"]
    return result


def verify_release(directory, pr_sha, main_sha=None, *, profile=STAGE_06):
    pull = read_json(directory / "pull.json")
    check_pull(pull, pr_sha, main_sha)
    pr = check_run(directory / "pr", pull, pr_sha, "pull_request", profile=profile)
    output = {"pr": pr}
    if main_sha:
        main = check_run(directory / "main", pull, main_sha, "push", profile=profile)
        _, parents = git_record(read_json(directory / "main/head.json"), main_sha)
        need(len(parents) == 2 and parents[1] == pr_sha, "final main is not the reviewed PR merge commit")
        need(main["run_id"] != pr["run_id"] and main["artifact_id"] != pr["artifact_id"]
             and main["tree_sha"] == pr["tree_sha"], "main is not an independently tested identical tree")
        output["main"] = main
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="private evidence directory, with PR and optional main subdirs")
    parser.add_argument("--pr-sha", required=True, help="full independently expected feature head SHA")
    parser.add_argument("--main-sha", help="also verify the PR merge and separate actual main push run")
    args = parser.parse_args()
    try:
        result = verify_release(args.directory, args.pr_sha, args.main_sha)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, zipfile.BadZipFile, zlib.error, struct.error) as e:
        parser.exit(1, f"Stage 06 acceptance not verified: {e}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
