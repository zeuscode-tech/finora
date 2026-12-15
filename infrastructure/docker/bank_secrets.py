"""Generate test-only envelope keyring in the Compose project's dedicated volume."""

import base64
import json
import os
import secrets
from pathlib import Path

directory = Path("/run/finora-banking")
path = directory / "keyring.json"


def key():
    return base64.b64encode(secrets.token_bytes(32)).decode("ascii")


# Single initializer, exclusive create, root-owned directory and read-only service mounts.
try:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o440)
except FileExistsError:
    pass
else:
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump({"active": "v1", "keys": {"v1": key()}, "lookup": key()}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.chown(path, 0, 10001)
