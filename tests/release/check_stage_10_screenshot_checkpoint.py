"""Retain validated synthetic screenshot bytes for review, not release acceptance."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from check_stage_10_actions import _screens


def verify_local(directory: Path) -> int:
    manifest = json.loads((directory / "stage10-release.json").read_text())
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    tree = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], text=True).strip()
    expected = {
        "status": "incomplete",
        "head_sha": head,
        "tested_checkout_sha": head,
        "tree_sha": tree,
        "event": os.environ["GITHUB_EVENT_NAME"],
        "run_id": int(os.environ["GITHUB_RUN_ID"]),
        "attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]),
    }
    if any(type(manifest.get(k)) is not type(v) or manifest[k] != v for k, v in expected.items()):
        raise ValueError("browser checkpoint is not bound to this failed workflow attempt")
    rows = manifest["screenshots"]
    if any(r["context"] != "authenticated-synthetic-local" for r in rows):
        raise ValueError("only the disposable synthetic browser context may be uploaded")

    class LocalPNGs:
        def read(self, name):
            path = directory / name
            if path.parent != directory or not path.is_file() or path.is_symlink():
                raise ValueError("not a regular checkpoint PNG")
            if not 0 < path.stat().st_size <= 8 * 1024 * 1024:
                raise ValueError("checkpoint PNG exceeds size bounds")
            return path.read_bytes()

    filenames = {p.name for p in directory.glob("release-*.png")}
    _screens(LocalPNGs(), rows, filenames)
    if sum((directory / name).stat().st_size for name in filenames) > 64 * 1024 * 1024:
        raise ValueError("checkpoint inventory exceeds size bounds")
    return len(filenames)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(f"Verified {verify_local(args.directory)} exact-attempt synthetic checkpoint PNGs.")
