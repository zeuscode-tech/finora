"""Create disposable, distinct per-job key material, outside checkout; never print it."""
from base64 import b64encode
import json
import os
from pathlib import Path
from secrets import token_bytes

if (os.environ.get("DJANGO_SETTINGS_MODULE") != "config.settings.ci" or
    os.environ.get("FINORA_BANK_MODE") != "synthetic_test" or os.environ.get("FINORA_BANK_ISOLATED_TEST") != "1" or
    os.environ.get("POSTGRES_HOST") not in {"localhost", "127.0.0.1", "::1"} or
    os.environ.get("POSTGRES_DB") not in {"finora_test", "finora_banking_benchmark_test"}):
    raise SystemExit("Require disposable synthetic-only CI.")
dest = Path(os.environ["FINORA_BANK_KEYRING_FILE"])
if dest.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
    raise SystemExit("Refusing key material in checkout")
if not dest.is_absolute():
    raise SystemExit("Require absolute temporary keyring path")
key = lambda: b64encode(token_bytes(32)).decode()
fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode=0o600)
with os.fdopen(fd, "w") as fh:
    json.dump({"active": "v1", "keys": {"v1": key()}, "lookup": key()}, fh)
