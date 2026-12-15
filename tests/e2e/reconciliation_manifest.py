"""Publish only synthetic, allowlisted evidence of the exact browser checkout."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
from shutil import copyfile
from struct import unpack
from subprocess import check_output

STATES = ("matched", "incomplete", "variance", "stale", "history", "review", "coverage", "viewer", "eur", "mobile")
JOURNEYS = {
    "owner-saved-observation-and-explicit-review",
    "editor-manual-match-no-coverage",
    "variance-investigation-no-adjustment",
    "missing-closing-followed-by-genuine-zero",
    "invalid-row-gap-reasoned-coverage-and-correction",
    "backdated-posting-retained-history-and-fresh-check",
    "switch-account-native-currency-and-business-midnight",
    "native-eur-versus-missing-and-resolved-fx",
    "canonical-seven-postings-duplicate-exclusion-links-and-paged-evidence",
    "active-settlement-blocks-whole-rollback-then-explicit-release",
    "viewer-tenant-revocation-and-stale-review-cursor",
    "mobile-exact-values-focus-validation-and-history",
}
WIDTHS = (1440, 1280, 768, 390)
STEPS = ("STACK", "MIGRATE", "STORAGE", "BROWSER", "RECONCILIATION")


def git(ref):
    return check_output(["git", "rev-parse", "--verify", ref], text=True).strip()


def collect(shots, out):
    journeys = json.loads((shots / "reconciliation-journeys.json").read_text())
    if not (
        isinstance(journeys, list)
        and all(isinstance(j, str) for j in journeys)
        and len(journeys) == len(JOURNEYS)
        and set(journeys) == JOURNEYS
    ):
        raise ValueError("Expected each named acceptance journey exactly once")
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


def diagnostic(shots, out):
    # Allowlist the failing stage and code location only. Never copy exception
    # text, screenshots of a failed interaction, response bodies or stack traces.
    src = shots / "reconciliation-failure.json"
    if not src.is_file() or src.is_symlink() or src.stat().st_size > 4096:
        return
    data = json.loads(src.read_text())
    if not (
        isinstance(data, dict)
        and data.get("stage") == "05.7"
        and data.get("case") in JOURNEYS | {"setup"}
        and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,95}", data.get("exception_class", ""))
        and isinstance(data.get("lines"), list)
    ):
        return
    lines = [
        {"file": frame["file"], "line": frame["line"]}
        for frame in data["lines"][:24]
        if isinstance(frame, dict)
        and re.fullmatch(r"[a-z0-9_]{1,64}\.py", frame.get("file", ""))
        and type(frame.get("line")) is int
        and 0 < frame["line"] < 100000
    ]
    sanitized = {"stage": "05.7", "case": data["case"],
                 "exception_class": data["exception_class"], "lines": lines}
    (out / "reconciliation-failure.json").write_text(json.dumps(sanitized, indent=2) + "\n")


def main():
    event = os.environ["GITHUB_EVENT_NAME"]
    checkout = git("HEAD")
    head = os.environ["GITHUB_SHA"]
    if event == "pull_request":
        head = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())["pull_request"]["head"]["sha"]
    tree = git("HEAD^{tree}")
    if event not in {"pull_request","push"} or checkout != head or not all(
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
            diagnostic(shots, out)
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
