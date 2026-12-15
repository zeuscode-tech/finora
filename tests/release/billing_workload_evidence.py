"""Bind a successful workload result to the relevant test checkout and run."""
import json
import os
from pathlib import Path
from subprocess import check_output
import sys

from check_stage_06_actions import commit_id, need, read_json, strict_json


def snapshot(log, out):
    rows = [line.removeprefix(b"FINORA_BILLING_WORKLOAD ") for line in log.read_bytes().splitlines()
            if line.startswith(b"FINORA_BILLING_WORKLOAD ")]
    need(len(rows) == 1, "Missing or ambiguous workload result")
    metrics = strict_json(rows[0])
    need(metrics["usage_count_primary_month"] == metrics["provider_count"]
         == metrics["provider_queue_processed_once"] == 20_000, "The full workload did not run")
    need(metrics["provider_db_pages"] == 400 and 0 < metrics["max_page_json_bytes"] <= 16_384,
         "Incorrect or unbounded paging evidence")
    for phase in ("usage_write","usage_replay","provider_enqueue","provider_process","provider_replay"):
        need(metrics[phase]["count"] == 20_000, "Incomplete timing phase: "+phase)
    event = os.environ["GITHUB_EVENT_NAME"]
    need(event in {"push","pull_request"},"Unexpected event")
    head = (read_json(Path(os.environ["GITHUB_EVENT_PATH"]))["pull_request"]["head"]["sha"]
            if event == "pull_request" else os.environ["GITHUB_SHA"])
    git = lambda ref: check_output(["git", "rev-parse", "--verify", ref],text=True).strip()
    need(commit_id(head)==git("HEAD"),"Workload did not run against exact feature or main HEAD")
    manifest = dict(head_sha=head, tested_checkout_sha=head, tree_sha=commit_id(git("HEAD^{tree}")),
                    event=event, run_id=int(os.environ["GITHUB_RUN_ID"]),
                    attempt=int(os.environ["GITHUB_RUN_ATTEMPT"]), workload=metrics)
    out.write_text(json.dumps(manifest,indent=2,sort_keys=True)+"\n")
    print(f"Bound full queued billing workload to {head} (run {manifest['run_id']}, attempt {manifest['attempt']})")


if __name__ == "__main__":
    snapshot(Path(sys.argv[1]),Path(sys.argv[2]))
