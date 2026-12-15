"""Exact-source allowlist for Stage 07 synthetic browser evidence. No raw provider data or HTML."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import struct

from reporting_manifest import git

WIDTHS = (1440, 1280, 768, 390)
STATES = ("disabled", "empty", "consent", "mapping", "active", "queued", "inbox", "pending",
          "duplicate", "posted", "rules", "revoked")
JOURNEYS = {
    "disabled-import-fallback", "owner-synthetic-consent", "cancelled-consent", "explicit-account-mapping",
    "queued-worker-recovery", "pending-never-posts", "posted-explicit-approval", "duplicate-delivery",
    "ambiguous-overlap", "distinct-with-reason", "stale-review", "protected-correction",
    "missing-fx-coverage", "rule-preview-accept", "rule-conflict-reject", "viewer-foreign-scope",
    "revoke-reconnect", "mobile-keyboard", "switch-workspace", "provider-snapshot-private-exports",
}
STEPS = ("STACK", "MIGRATE", "STORAGE", "BROWSER", "BANKING")


def validate(shots):
    journeys = json.loads((shots / "banking-journeys.json").read_bytes())
    if not isinstance(journeys, list) or len(journeys) != len(JOURNEYS) or set(journeys) != JOURNEYS:
        raise ValueError("Missing, duplicate or unrelated banking journey")
    rows, digests = [], set()
    for state in STATES:
        for width in WIDTHS:
            name = f"banking-{state}-{width}.png"
            f = shots / name
            if f.is_symlink() or not f.is_file() or not 1024 <= f.stat().st_size <= 16 * 1024**2:
                raise ValueError("Missing or invalid PNG: " + name)
            data = f.read_bytes()
            w, h = struct.unpack(">II", data[16:24])
            digest = sha256(data).hexdigest()
            if (data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR"
                or data[-8:] != bytes.fromhex("49454e44ae426082") or w != width
                or not 320 <= h <= 24000 or digest in digests):
                raise ValueError("Invalid or duplicate screenshot: " + name)
            digests.add(digest)
            rows.append(dict(file=name, state=state, width=w, height=h, bytes=len(data), sha256=digest))
    return journeys, rows


def main():
    event = os.environ["GITHUB_EVENT_NAME"]
    checkout = git("HEAD")
    tree = git("HEAD^{tree}")
    head = (json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())["pull_request"]["head"]["sha"]
            if event == "pull_request" else checkout)
    if (event not in ("push", "pull_request") or checkout != os.environ["GITHUB_SHA"]
        or any(not re.fullmatch("[0-9a-f]{40}", x) for x in (checkout, head, tree))):
        raise ValueError("Unverified banking checkout")
    steps = {k.lower(): os.environ[k] for k in STEPS}
    status = dict(job="banking-browser", event=event, head_sha=head, tested_checkout_sha=checkout,
                  tree_sha=tree, run_id=os.environ["GITHUB_RUN_ID"], attempt=os.environ["GITHUB_RUN_ATTEMPT"],
                  steps=steps)
    shots = Path(__file__).resolve().parent / "screenshots"
    out = shots / "banking-evidence"
    out.mkdir(parents=True, exist_ok=False)
    try:
        if not all(x == "success" for x in steps.values()):
            raise ValueError("A required banking step failed or was skipped")
        journeys, rows = validate(shots)
        for row in rows:
            # Copy only after the entire matrix passes; failures never publish partial screenshots.
            (out / row["file"]).write_bytes((shots / row["file"]).read_bytes())
        status.update(journeys=journeys, screenshots=rows)
        steps["evidence"] = "success"
        print(f"Verified {len(journeys)} named journeys / {len(rows)} unique screenshots; "
              f"head={head}, checkout={checkout}, tree={tree}")
    finally:
        steps.setdefault("evidence", "failure")
        (out / "banking-ci-status.json").write_text(json.dumps(status, indent=2) + "\n")


if __name__ == "__main__":
    main()
