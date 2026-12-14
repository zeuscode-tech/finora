#!/usr/bin/env python3
"""Verify already downloaded GitHub Actions JSON without mutating the repository.

Download /repos/zeuscode-tech/finora/actions/runs/RUN and /jobs?per_page=100
separately for the exact final PR and for the distinct main push. Save responses
as local files (no API credentials or logs needed by this tool). This verifies
the accounting of required jobs, not the contents of their logs or artifacts.
"""
import argparse
import json
from pathlib import Path
import re

EXPECTED = frozenset(
    {
        "backend",
        "frontend",
        "security",
        "compose-smoke",
        "transaction-browser",
        "financial-browser",
        "relationship-browser",
        "fx-browser",
        "import-browser",
        "obligation-browser",
        "reconciliation-browser",
    }
)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def verify(run, job_page, *, sha, event):
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("an exact full commit SHA is required")
    wanted = (sha, event, "completed", "success")
    actual = tuple(run.get(k) for k in ("head_sha", "event", "status", "conclusion"))
    if actual != wanted:
        raise ValueError(f"run identity/result mismatch: {actual!r}")
    if event == "push" and run.get("head_branch") != "main":
        raise ValueError("release push workflow is not for main")
    if run.get("path") not in (
        ".github/workflows/foundation.yml",
        ".github/workflows/foundation.yml@refs/heads/main",
    ):
        raise ValueError("unexpected workflow path")
    rows = job_page["jobs"]
    if len(rows) != job_page["total_count"]:
        raise ValueError("truncated job page")
    if {row["name"] for row in rows} != EXPECTED or len(rows) != len(EXPECTED):
        raise ValueError("required named jobs missing, duplicated or unexpected")
    for row in rows:
        if (row["status"], row["conclusion"]) != ("completed", "success"):
            raise ValueError(f"required job did not pass: {row['name']}")
        if row["run_id"] != run["id"] or row["head_sha"] != sha:
            raise ValueError(f"job identity mismatch: {row['name']}")
    return {"run": run["id"], "sha": sha, "jobs": sorted(EXPECTED)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for prefix in ("pr", "main"):
        for item in ("run", "jobs", "sha"):
            parser.add_argument(f"--{prefix}-{item}", required=True)
    args = parser.parse_args()
    try:
        pr = verify(load(args.pr_run), load(args.pr_jobs), sha=args.pr_sha, event="pull_request")
        main_run = verify(load(args.main_run), load(args.main_jobs), sha=args.main_sha, event="push")
        if pr["run"] == main_run["run"] or pr["sha"] == main_run["sha"]:
            raise ValueError("the release gate requires a distinct merged main push")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        parser.exit(1, f"release acceptance not verified: {exc}\n")
    print(json.dumps({"pr": pr, "main": main_run}, indent=2))


if __name__ == "__main__":
    main()
