"""Local Compose only. Generate once in a private volume; no values in Git or logs."""

import base64, os, secrets
from pathlib import Path

base = Path("/run/finora-import")
for name, value in (
    ("key", base64.b64encode(secrets.token_bytes(32)).decode()),
    ("access", "finora-" + secrets.token_hex(8)),
    ("secret", secrets.token_urlsafe(40)),
):
    path = base / name if name == "key" else Path("/run/finora-store") / name
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o440)
    except FileExistsError:
        continue
    with os.fdopen(fd, "w") as f:
        f.write(value)
    os.chown(path, 10001, 10001)
