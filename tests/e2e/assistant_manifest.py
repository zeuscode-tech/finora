"""Public allowlist of synthetic screenshots and exact runner identity, never private payloads or traces."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys

from reporting_manifest import git

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "release"))
from check_stage_06_actions import png_dimensions
from check_stage_08_actions import STAGE_08 as P

JOURNEYS = P.journeys
STATES = P.states
WIDTHS = (1440, 1280, 768, 390)


def main():
    shots = HERE / "screenshots"
    out = shots / "assistant-evidence"
    out.mkdir(parents=True, exist_ok=False)
    ev = os.environ["GITHUB_EVENT_NAME"]
    co, tree = git("HEAD"), git("HEAD^{tree}")
    head = (json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())["pull_request"]["head"]["sha"]
            if ev == "pull_request" else os.environ["GITHUB_SHA"])
    if (ev not in {"push","pull_request"} or co != head
            or not all(re.fullmatch(r"[a-f0-9]{40}", x) for x in (co,head,tree))):
        raise ValueError("Unexpected checkout or event")
    steps = {k: os.environ[k.upper()] for k in sorted(P.steps-{"evidence"})}
    status = dict(job=P.job, event=ev, head_sha=head, tested_checkout_sha=co, tree_sha=tree,
                  run_id=os.environ["GITHUB_RUN_ID"], attempt=os.environ["GITHUB_RUN_ATTEMPT"], steps=steps)
    try:
        if any(v!="success" for v in steps.values()):
            raise ValueError("A required assistant job step did not pass")
        done = json.loads((shots / "assistant-journeys.json").read_bytes())
        if len(done) != len(JOURNEYS) or set(done) != JOURNEYS:
            raise ValueError("Missing or duplicate assistant journeys")
        rows, hashes = [], set()
        for state in sorted(STATES):
            for w in WIDTHS:
                name=f"assistant-{state}-{w}.png"
                p=shots / name
                if p.is_symlink() or not p.is_file() or not 1024 <= p.stat().st_size <= 16*1024**2:
                    raise ValueError("Missing or invalid assistant screenshot: "+name)
                data = p.read_bytes()
                width, height = png_dimensions(data)
                digest = sha256(data).hexdigest()
                if width != w or digest in hashes:
                    raise ValueError("Duplicate or wrong-size assistant screenshot: "+name)
                hashes.add(digest)
                rows.append(dict(file=name,state=state,width=w,height=height,bytes=len(data),sha256=digest))
        for row in rows:
            (out/row["file"]).write_bytes((shots/row["file"]).read_bytes())
        status.update(journeys=done, screenshots=rows)
        steps["evidence"]="success"
        print(f"Verified {len(done)} journeys and {len(rows)} distinct decodable screenshots; head={head}, checkout={co}, tree={tree}")
    finally:
        steps.setdefault("evidence","failure")
        (out/P.status_file).write_text(json.dumps(status,indent=2)+"\n")


if __name__=="__main__":
    main()
