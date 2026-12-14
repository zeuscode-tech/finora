"""Publish only synthetic, allowlisted evidence of the exact browser checkout."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
from shutil import copyfile
from struct import unpack
from subprocess import check_output

STATES = ("matched", "incomplete", "variance", "stale", "history", "review", "coverage", "viewer")
WIDTHS = (1440, 1280, 768, 390)
STEPS = ("STACK", "MIGRATE", "STORAGE", "BROWSER", "RECONCILIATION")


def git(ref):
    return check_output(["git", "rev-parse", "--verify", ref], text=True).strip()


def collect(shots, out):
    journeys = json.loads((shots / "reconciliation-journeys.json").read_text())
    if (not isinstance(journeys, list) or len(journeys) < 12 or
        not all(isinstance(j, str) and 1 <= len(j.strip()) <= 180 and j.isprintable() for j in journeys)
        or len(set(journeys)) != len(journeys)):
        raise ValueError("Expected at least 12 unique completed synthetic journeys")
    matrix = []
    for state in STATES:
        for width in WIDTHS:
            name = f"reconciliation-{state}-{width}.png"
            src = shots / name
            if src.is_symlink() or not src.is_file():
                raise ValueError(f"Missing screenshot: {name}")
            data = src.read_bytes()
            if (data[:8] != bytes.fromhex("89504e470d0a1a0a") or data[12:16] != b"IHDR"
                or data[-8:] != bytes.fromhex("49454e44ae426082")):
                raise ValueError(f"Invalid PNG: {name}")
            w, h = unpack(">II", data[16:24])
            if w != width or not h:
                raise ValueError(f"Incorrect dimensions: {name}")
            matrix.append(dict(file=name, state=state, width=w, height=h,
                               bytes=len(data), sha256=sha256(data).hexdigest()))
            copyfile(src, out / name)
    return journeys, matrix


def main():
    event = os.environ["GITHUB_EVENT_NAME"]
    checkout = git("HEAD")
    head = checkout
    if event == "pull_request":
        head = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())["pull_request"]["head"]["sha"]
    tree = git("HEAD^{tree}")
    if checkout != os.environ["GITHUB_SHA"] or not all(
        re.fullmatch("[a-f0-9]{40}", value) for value in (checkout, head, tree)
    ):
        raise ValueError("Unexpected checkout or event identity")
    steps = {k.lower(): os.environ[k] for k in STEPS}
    proof = dict(job="reconciliation-browser", event=event, tested_checkout_sha=checkout,
                 head_sha=head, tree_sha=tree, run_id=os.environ["GITHUB_RUN_ID"],
                 attempt=os.environ["GITHUB_RUN_ATTEMPT"], steps=steps)
    shots = Path(__file__).resolve().parent / "screenshots"
    out = shots / "reconciliation-evidence"
    out.mkdir(parents=True, exist_ok=False)
    try:
        if not all(x == "success" for x in steps.values()):
            raise RuntimeError("A required reconciliation step failed or was not executed")
        journeys, matrix = collect(shots, out)
        proof.update(journeys=journeys, screenshots=matrix)
        steps["evidence"] = "success"
        print(f"Verified {len(journeys)} named journeys and {len(matrix)} screenshots; "
              f"head={head} checkout={checkout} tree={tree}")
    finally:
        steps.setdefault("evidence", "failure")
        (out / "reconciliation-ci-status.json").write_text(json.dumps(proof, indent=2) + "\n")


if __name__ == "__main__":
    main()
