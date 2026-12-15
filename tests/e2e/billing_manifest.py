"""Export only actual synthetic Chromium screenshots bound to the exact checkout."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys

from reporting_manifest import git

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "release"))
from check_stage_06_actions import MAX_PNG, png_dimensions, read_json
from check_stage_09_actions import STAGE_09 as PROFILE

WIDTHS = (1440, 1280, 768, 390)


def collect(shots, journeys):
    expected = PROFILE.journeys
    if (not isinstance(journeys, list) or not all(isinstance(x, str) for x in journeys)
            or len(journeys) != len(expected) or set(journeys) != expected):
        raise ValueError("Missing or duplicate billing journey")
    rows = []
    hashes = set()
    for state in sorted(PROFILE.states):
        for width in WIDTHS:
            name = f"billing-{state}-{width}.png"
            src = shots / name
            if src.is_symlink() or not src.is_file() or not 1024 <= src.stat().st_size <= MAX_PNG:
                raise ValueError("Missing or invalid billing screenshot: "+name)
            data = src.read_bytes()
            actual_width, height = png_dimensions(data)
            digest = sha256(data).hexdigest()
            if actual_width != width or digest in hashes:
                raise ValueError("Duplicate or wrong-size billing screenshot: "+name)
            hashes.add(digest)
            rows.append((dict(file=name,state=state,width=width,height=height,
                              bytes=len(data),sha256=digest),data))
    return rows


def main():
    event = os.environ["GITHUB_EVENT_NAME"]
    if event not in {"push","pull_request"}:
        raise ValueError("Unrecognized Actions event")
    checkout, tree = git("HEAD"), git("HEAD^{tree}")
    head = (read_json(Path(os.environ["GITHUB_EVENT_PATH"]))["pull_request"]["head"]["sha"]
            if event == "pull_request" else os.environ["GITHUB_SHA"])
    if checkout != head or not all(re.fullmatch(r"[a-f0-9]{40}", x) for x in (head, checkout, tree)):
        raise ValueError("Checkout is not the exact Actions head")
    run_id, attempt = (os.environ[key] for key in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT"))
    if not all(re.fullmatch(r"[1-9][0-9]*", val) for val in (run_id, attempt)):
        raise ValueError("Invalid Actions run or attempt")
    steps = {k: os.environ[k.upper()] for k in sorted(PROFILE.steps - {"evidence"})}
    if any(value != "success" for value in steps.values()):
        raise ValueError("A required billing browser step did not pass")
    shots = HERE / "screenshots"
    journey_file = shots / "billing-journeys.json"
    if journey_file.is_symlink():
        raise ValueError("Journey list cannot be a symlink")
    journeys = read_json(journey_file)
    collected = collect(shots, journeys)
    out = shots / "billing-evidence"
    out.mkdir(exist_ok=False)
    for row, data in collected:
        (out / row["file"]).write_bytes(data)
    steps["evidence"] = "success"
    status = dict(job=PROFILE.job, event=event, head_sha=head, tested_checkout_sha=checkout,
                  tree_sha=tree, run_id=run_id, attempt=attempt, steps=steps,
                  journeys=journeys, screenshots=[row for row, _ in collected])
    (out / PROFILE.status_file).write_text(json.dumps(status,indent=2)+"\n")
    print(f"Bound {len(journeys)} real journeys and {len(collected)} unique screenshots: head={head}, tree={tree}")


if __name__ == "__main__":
    main()
