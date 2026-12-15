"""Generate unique test/development assistant envelopes in the isolated project volume."""

import base64
import json
import os
from pathlib import Path
import secrets
import tempfile

directory = Path("/run/finora-assistant")
target = directory / "keyring.json"


def random_key():
    return base64.b64encode(secrets.token_bytes(32)).decode("ascii")


if not target.exists():
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=directory) as stream:
        json.dump({"active": "v1", "keys": {"v1": random_key()}, "lookup": random_key()}, stream)
        stream.flush()
        os.fsync(stream.fileno())
        os.fchown(stream.fileno(), 0, 10001)
        os.fchmod(stream.fileno(), 0o440)
        try:
            os.link(stream.name, target, follow_symlinks=False)
        except FileExistsError:
            # Another successful init wins. Never silently rotate existing material.
            pass
