import json
import subprocess
import sys
from pathlib import Path
from .parser import Reject, FILE


def parse_private(data, fmt, options=None):
    if len(data) > FILE:
        raise Reject("file_size")
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(Path(__file__).with_name("parser.py"))],
            input=json.dumps({**(options or {}), "format": fmt}).encode()
            + b"\n"
            + data,
            capture_output=True,
            timeout=20,
            env={"LANG": "C.UTF-8"},
            close_fds=True,
            check=False,
        )
        if result.returncode or len(result.stdout) > 48 * 1024 * 1024:
            raise Reject("parser_limit")
        parsed = json.loads(result.stdout)
        if "error" in parsed:
            raise Reject(parsed["error"])
        return parsed
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        raise Reject("parser_unavailable") from None
